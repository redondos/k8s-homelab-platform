#!/usr/bin/env python3
"""Run with the same pinned HA uv environment as check-home-assistant-services.py."""

import importlib.util
import unittest
from pathlib import Path

import yaml

SPEC = importlib.util.spec_from_file_location(
    "check_ha", Path(__file__).with_name("check-home-assistant-services.py")
)
CHECK = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(CHECK)


class ServiceValidationTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.schemas, self.notify_schema = await CHECK.notification_schemas()

    def validate(self, actions):
        return CHECK.validate([("fixture", actions)], self.schemas, self.notify_schema)

    async def test_incident_rejected_by_service_schema(self):
        from homeassistant.helpers import config_validation as cv

        fixture = yaml.safe_load(CHECK.FIXTURE.read_text())
        # This is why config/envelope validation alone missed the incident.
        cv.SERVICE_SCHEMA(fixture["automation"][0]["action"][0])
        counts, _, errors = CHECK.validate(
            list(CHECK.sequences(fixture)), self.schemas, self.notify_schema
        )
        self.assertEqual(counts["actions"], 1)
        self.assertEqual(len(errors), 1)
        self.assertIn("notification_id", errors[0])

    async def test_both_correct_notification_forms(self):
        counts, uncovered, errors = self.validate(
            [
                {
                    "service": "notify.persistent_notification",
                    "data": {"message": "{{ trigger.id }}", "data": {"notification_id": "test"}},
                },
                {
                    "action": "persistent_notification.create",
                    "data": {"message": "{{ trigger.id }}", "notification_id": "test"},
                },
            ]
        )
        self.assertFalse(errors)
        self.assertFalse(uncovered)
        self.assertEqual(counts["service_data"], 2)

    async def test_every_control_flow_branch(self):
        bad = {
            "action": "notify.persistent_notification",
            "data": {"message": "test", "notification_id": "bad"},
        }
        actions = [
            {"choose": [{"conditions": [], "sequence": [bad]}], "default": [bad]},
            {"if": [], "then": [bad], "else": [bad]},
            {"repeat": {"count": 1, "sequence": [bad]}},
            {"parallel": [bad, {"sequence": [bad]}]},
        ]
        counts, _, errors = self.validate(actions)
        self.assertEqual(counts["actions"], 7)
        self.assertEqual(len(errors), 7)

    async def test_notification_payload_is_not_an_action(self):
        counts, _, errors = self.validate(
            [
                {
                    "action": "notify.mobile_app_test",
                    "data": {
                        "message": "test",
                        "data": {"actions": [{"action": "OPEN", "title": "Open"}]},
                    },
                }
            ]
        )
        self.assertEqual(counts["actions"], 1)
        self.assertFalse(errors)

    async def test_data_template_and_target_reach_service_validator(self):
        _, _, errors = self.validate(
            [
                {
                    "service": "notify.persistent_notification",
                    "data_template": {"message": "{{ trigger.id }}", "notification_id": "bad"},
                },
                {
                    "action": "persistent_notification.create",
                    "data": {"message": "test"},
                    "target": {"entity_id": "light.test"},
                },
            ]
        )
        self.assertEqual(len(errors), 2)
        self.assertIn("notification_id", errors[0])
        self.assertIn("entity_id", errors[1])

    async def test_envelope_validation_and_explicit_coverage_gaps(self):
        counts, uncovered, errors = self.validate(
            [
                {"action": "notify.persistent_notification", "unexpected": True},
                {"action": "{{ service_name }}", "data": {}},
                {"action": "light.turn_on", "data": {}},
                {"action": "notify.persistent_notification", "data": "{{ payload }}"},
            ]
        )
        self.assertEqual(counts["actions"], 4)
        self.assertEqual(len(errors), 1)
        self.assertEqual(sum(uncovered.values()), 3)

    async def test_scripts_and_named_package_blocks(self):
        document = {
            "automation lights": [{"actions": [{"action": "scene.turn_on"}]}],
            "script": {
                "test": {
                    "sequence": [
                        {
                            "action": "persistent_notification.dismiss",
                            "data": {"notification_id": "test"},
                        }
                    ]
                }
            },
        }
        roots = list(CHECK.sequences(document))
        self.assertEqual(len(roots), 2)
        counts, uncovered, errors = CHECK.validate(roots, self.schemas, self.notify_schema)
        self.assertEqual(counts["service_data"], 1)
        self.assertEqual(uncovered["scene.turn_on"], 1)
        self.assertFalse(errors)


if __name__ == "__main__":
    unittest.main()
