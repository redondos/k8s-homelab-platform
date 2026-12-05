#!/usr/bin/env python3
"""Validate rendered HA service actions with the deployed version's own schemas.

Requires helm, uv and PyYAML. No HA server, credentials or device access.
The worker runs in an isolated uv environment with the exact HA image-tag version.
"""

import argparse
import asyncio
import copy
import importlib.metadata
import json
import subprocess
import sys
import tempfile
from collections import Counter
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "argocd/home-assistant/home-assistant"
FIXTURE = ROOT / "scripts/fixtures/home-assistant/invalid-notification.yaml"


class ConfigLoader(yaml.SafeLoader):
    """Parse package structure without resolving secrets, env vars or includes."""


ConfigLoader.add_multi_constructor("!", lambda loader, tag, node: loader.construct_scalar(node))


def sequences(document, kind=None):
    """Yield only automation/script action roots, never notification payloads."""
    if kind == "automations":
        for index, automation in enumerate(document or []):
            yield f"automation[{index}]", automation.get("actions", automation.get("action", []))
    elif kind == "scripts":
        for name, script in (document or {}).items():
            yield f"script.{name}", script["sequence"]
    elif isinstance(document, dict):
        for key, value in document.items():
            domain = key.split()[0]
            if domain == "automation":
                yield from sequences(value, "automations")
            elif domain == "script":
                yield from sequences(value, "scripts")


def service_actions(sequence, path):
    """Traverse HA control flow, including every branch regardless of conditions."""
    if isinstance(sequence, dict):
        sequence = [sequence]
    for index, action in enumerate(sequence):
        here = f"{path}[{index}]"
        if any(key in action for key in ("service", "action", "service_template")):
            yield here, action
        for key in ("sequence", "then", "else", "default", "parallel"):
            if key in action:
                yield from service_actions(action[key], f"{here}.{key}")
        for index, choice in enumerate(action.get("choose", [])):
            yield from service_actions(choice["sequence"], f"{here}.choose[{index}].sequence")
        if "repeat" in action:
            yield from service_actions(action["repeat"]["sequence"], f"{here}.repeat.sequence")


def collect_sources(rendered):
    sources = []
    for manifest in yaml.safe_load_all(rendered):
        if not manifest or manifest.get("kind") != "ConfigMap":
            continue
        for name, content in manifest.get("data", {}).items():
            if name.endswith((".yaml", ".yml")):
                document = yaml.load(content, Loader=ConfigLoader)
                for path, sequence in sequences(document):
                    sources.append(
                        (f"ConfigMap/{manifest['metadata']['name']}/{name}:{path}", sequence)
                    )
    for kind in ("automations", "scripts", "scenes"):
        directory = APP / kind
        if not directory.exists():
            continue
        for file in sorted(directory.rglob("*")):
            if file.suffix not in (".yaml", ".yml"):
                continue
            document = yaml.load(file.read_text(), Loader=ConfigLoader)
            # Scenes contain entity states, not action sequences; parse them only.
            for path, sequence in sequences(document, kind):
                sources.append((f"{file.relative_to(ROOT)}:{path}", sequence))
    if not sources:
        raise ValueError("no automation/script sequences extracted from chart or snapshots")
    return sources


async def notification_schemas():
    from homeassistant.components import persistent_notification
    from homeassistant.components.notify.const import NOTIFY_SERVICE_SCHEMA
    from homeassistant.core import HomeAssistant

    # Register, but never execute, actual service handlers. No HA startup or I/O.
    with tempfile.TemporaryDirectory(prefix="ha-service-registry-") as config:
        hass = HomeAssistant(config)
        await persistent_notification.async_setup(hass, {})
        schemas = {
            f"persistent_notification.{name}": service.schema
            for name, service in hass.services.async_services()["persistent_notification"].items()
        }
    return schemas, NOTIFY_SERVICE_SCHEMA


def validate(sources, schemas, notify_schema):
    from homeassistant.helpers import config_validation as cv
    from homeassistant.helpers.template import is_template_string

    counts = Counter()
    uncovered = Counter()
    errors = []
    for source, sequence in sources:
        for path, action in service_actions(sequence, source):
            counts["actions"] += 1
            try:
                normalized = cv.SERVICE_SCHEMA(copy.deepcopy(action))
                name = normalized.get("action", normalized.get("service_template"))
                if not isinstance(name, str) or is_template_string(name):
                    uncovered["dynamic service name"] += 1
                    continue
                schema = schemas.get(name)
                # All legacy notify platforms register NOTIFY_SERVICE_SCHEMA.
                # send_message is an entity service with a different schema.
                if name.startswith("notify.") and name != "notify.send_message":
                    schema = notify_schema
                if schema is None:
                    uncovered[name] += 1
                    continue
                data = action.get("data", {})
                data_template = action.get("data_template", {})
                if not isinstance(data, dict) or not isinstance(data_template, dict):
                    uncovered[f"{name} (whole-data template)"] += 1
                    continue
                # Match script service-data merging before ServiceRegistry validation.
                data = {**data, **data_template}
                if "entity_id" in action:
                    data["entity_id"] = action["entity_id"]
                if "target" in action:
                    if not isinstance(action["target"], dict):
                        uncovered[f"{name} (whole-target template)"] += 1
                        continue
                    data.update(action["target"])
                schema(data)
                counts["service_data"] += 1
            except Exception as error:
                # HA uses probatio/voluptuous across releases. Preserve its diagnostic.
                # Never print action data, which could contain credentials.
                errors.append(f"{path}: {type(error).__name__}: {error}")
    return counts, uncovered, errors


async def worker(bundle):
    version = importlib.metadata.version("homeassistant")
    if version != bundle["version"]:
        raise ValueError(f"HA version mismatch: installed {version}, expected {bundle['version']}")
    schemas, notify_schema = await notification_schemas()
    regression = yaml.safe_load(FIXTURE.read_text())
    fixture_sources = list(sequences(regression))
    _, _, errors = validate(fixture_sources, schemas, notify_schema)
    if len(errors) != 1 or "notification_id" not in errors[0]:
        raise ValueError(f"incident fixture did not fail at notification_id: {errors}")
    print(f"PASS regression: rejected incident fixture: {errors[0]}")
    regression["automation"][0]["action"][0]["data"].pop("notification_id")
    regression["automation"][0]["action"][0]["data"]["data"] = {"notification_id": "fixture"}
    _, _, errors = validate(list(sequences(regression)), schemas, notify_schema)
    if errors:
        raise ValueError(f"valid nested notify data rejected: {errors}")
    counts, uncovered, errors = validate(bundle["sources"], schemas, notify_schema)
    for error in errors:
        print(f"ERROR {error}", file=sys.stderr)
    print(
        f"HA {version}: {counts['actions']} service action envelopes; "
        f"{counts['service_data']} notification data schemas; {len(errors)} errors"
    )
    for name, count in sorted(uncovered.items()):
        print(f"UNCOVERED service data: {name}: {count}")
    if not counts["actions"]:
        raise ValueError("no service actions found; refusing an empty validation")
    return int(bool(errors))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rendered", type=Path, help="use an existing helm template output")
    parser.add_argument(
        "--fixture", type=Path, help="validate a package fixture instead of repo config"
    )
    parser.add_argument("--worker", type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.worker:
        return asyncio.run(worker(json.loads(args.worker.read_text())))
    app = yaml.safe_load((APP / "app.yaml").read_text())
    values = yaml.safe_load((ROOT / app["valuesPath"]).read_text())
    image = values["image"]
    if image["repository"] != "ghcr.io/home-assistant/home-assistant":
        raise ValueError(
            "expected official HA image; update validation for a different distribution"
        )
    version = str(image["tag"])
    if args.fixture:
        sources = list(sequences(yaml.safe_load(args.fixture.read_text())))
    else:
        rendered = (
            args.rendered.read_text()
            if args.rendered
            else subprocess.check_output(
                [
                    "helm",
                    "template",
                    app["name"],
                    f"oci://{app['helmRepo']}/{app['chart']}",
                    "--version",
                    str(app["version"]),
                    "--namespace",
                    app["namespace"],
                    "--kube-version",
                    "1.35.5",
                    "-f",
                    str(ROOT / app["valuesPath"]),
                ],
                text=True,
            )
        )
        sources = collect_sources(rendered)
    with tempfile.TemporaryDirectory(prefix="ha-service-check-") as temporary:
        bundle = Path(temporary) / "bundle.json"
        bundle.write_text(json.dumps({"version": version, "sources": sources}))
        return subprocess.call(
            [
                "uv",
                "run",
                "--no-project",
                "--python",
                "3.14.7",
                "--with",
                f"homeassistant=={version}",
                "python",
                str(Path(__file__).resolve()),
                "--worker",
                str(bundle),
            ]
        )


if __name__ == "__main__":
    sys.exit(main())
