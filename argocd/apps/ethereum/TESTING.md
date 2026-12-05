# Testing Ethereum Nodes with Smart Contracts

This guide walks you through testing your Reth + Lighthouse nodes on the Hoodi testnet by deploying and interacting with smart contracts.

## Prerequisites

1. **Node.js and npm** installed on your local machine
2. **Python 3** with web3.py (alternative approach)
3. **Testnet ETH** from a Hoodi faucet

## Setup Options

### Option 1: Using Hardhat (Recommended)

#### 1. Install Hardhat and dependencies

```bash
cd ~/ethereum-testing
npm init -y
npm install --save-dev hardhat @nomicfoundation/hardhat-toolbox
npx hardhat init
```

#### 2. Configure Hardhat for your node

Edit `hardhat.config.js`:

```javascript
require("@nomicfoundation/hardhat-toolbox");

module.exports = {
  solidity: "0.8.19",
  networks: {
    hoodi: {
      url: "http://localhost:8545",  // Port-forward to your Reth RPC
      chainId: 20240123,  // Hoodi testnet chain ID
      accounts: ["YOUR_PRIVATE_KEY_HERE"]  // Never commit this!
    }
  }
};
```

#### 3. Port-forward to your Reth RPC endpoint

```bash
kubectl port-forward -n ethereum svc/reth 8545:8545
```

#### 4. Create a simple smart contract

Create `contracts/SimpleStorage.sol`:

```solidity
// SPDX-License-Identifier: MIT
pragma solidity ^0.8.19;

contract SimpleStorage {
    uint256 private value;
    
    event ValueChanged(uint256 newValue);
    
    function setValue(uint256 newValue) public {
        value = newValue;
        emit ValueChanged(newValue);
    }
    
    function getValue() public view returns (uint256) {
        return value;
    }
}
```

#### 5. Create a deployment script

Create `scripts/deploy.js`:

```javascript
const hre = require("hardhat");

async function main() {
  console.log("Deploying SimpleStorage contract...");
  
  const SimpleStorage = await hre.ethers.getContractFactory("SimpleStorage");
  const simpleStorage = await SimpleStorage.deploy();
  
  await simpleStorage.waitForDeployment();
  
  const address = await simpleStorage.getAddress();
  console.log("SimpleStorage deployed to:", address);
  
  // Test the contract
  console.log("Setting value to 42...");
  const tx = await simpleStorage.setValue(42);
  await tx.wait();
  
  console.log("Reading value...");
  const value = await simpleStorage.getValue();
  console.log("Current value:", value.toString());
}

main()
  .then(() => process.exit(0))
  .catch((error) => {
    console.error(error);
    process.exit(1);
  });
```

#### 6. Deploy and test

```bash
npx hardhat run scripts/deploy.js --network hoodi
```

---

### Option 2: Using Python and web3.py

#### 1. Install dependencies

```bash
pip install web3 py-solc-x
python -c "from solcx import install_solc; install_solc('0.8.19')"
```

#### 2. Create a Python test script

Create `test_contract.py`:

```python
from web3 import Web3
from solcx import compile_source
import os

# Connect to your node
w3 = Web3(Web3.HTTPProvider('http://localhost:8545'))

# Check connection
if not w3.is_connected():
    print("Failed to connect to Ethereum node")
    exit(1)

print(f"Connected to Ethereum node")
print(f"Chain ID: {w3.eth.chain_id}")
print(f"Latest block: {w3.eth.block_number}")

# Your private key (NEVER commit this!)
private_key = os.environ.get('PRIVATE_KEY')
if not private_key:
    print("Set PRIVATE_KEY environment variable")
    exit(1)

account = w3.eth.account.from_key(private_key)
print(f"Using account: {account.address}")

# Smart contract source code
contract_source = '''
// SPDX-License-Identifier: MIT
pragma solidity ^0.8.19;

contract SimpleStorage {
    uint256 private value;
    
    event ValueChanged(uint256 newValue);
    
    function setValue(uint256 newValue) public {
        value = newValue;
        emit ValueChanged(newValue);
    }
    
    function getValue() public view returns (uint256) {
        return value;
    }
}
'''

# Compile contract
compiled_sol = compile_source(contract_source, output_values=['abi', 'bin'])
contract_interface = compiled_sol['<stdin>:SimpleStorage']

# Deploy contract
SimpleStorage = w3.eth.contract(
    abi=contract_interface['abi'],
    bytecode=contract_interface['bin']
)

# Build transaction
nonce = w3.eth.get_transaction_count(account.address)
transaction = SimpleStorage.constructor().build_transaction({
    'chainId': w3.eth.chain_id,
    'from': account.address,
    'nonce': nonce,
    'gas': 2000000,
    'gasPrice': w3.eth.gas_price
})

# Sign and send transaction
signed_txn = w3.eth.account.sign_transaction(transaction, private_key)
tx_hash = w3.eth.send_raw_transaction(signed_txn.raw_transaction)
print(f"Deployment transaction hash: {tx_hash.hex()}")

# Wait for transaction receipt
tx_receipt = w3.eth.wait_for_transaction_receipt(tx_hash)
print(f"Contract deployed at: {tx_receipt.contractAddress}")

# Interact with contract
contract = w3.eth.contract(
    address=tx_receipt.contractAddress,
    abi=contract_interface['abi']
)

# Set value
print("\nSetting value to 42...")
nonce += 1
set_tx = contract.functions.setValue(42).build_transaction({
    'chainId': w3.eth.chain_id,
    'from': account.address,
    'nonce': nonce,
    'gas': 100000,
    'gasPrice': w3.eth.gas_price
})

signed_set = w3.eth.account.sign_transaction(set_tx, private_key)
set_hash = w3.eth.send_raw_transaction(signed_set.raw_transaction)
w3.eth.wait_for_transaction_receipt(set_hash)
print(f"Value set! Transaction: {set_hash.hex()}")

# Get value
print("\nReading value...")
value = contract.functions.getValue().call()
print(f"Current value: {value}")
```

#### 3. Run the test

```bash
# Port-forward to Reth
kubectl port-forward -n ethereum svc/reth 8545:8545 &

# Set your private key
export PRIVATE_KEY="your_private_key_here"

# Run the script
python test_contract.py
```

---

### Option 3: Using Foundry (For advanced users)

```bash
# Install Foundry
curl -L https://foundry.paradigm.xyz | bash
foundryup

# Create project
forge init my-project
cd my-project

# Create test contract
cat > src/SimpleStorage.sol << 'EOF'
// SPDX-License-Identifier: MIT
pragma solidity ^0.8.19;

contract SimpleStorage {
    uint256 private value;
    
    function setValue(uint256 newValue) public {
        value = newValue;
    }
    
    function getValue() public view returns (uint256) {
        return value;
    }
}
EOF

# Deploy (with port-forward running)
forge create --rpc-url http://localhost:8545 \
  --private-key YOUR_PRIVATE_KEY \
  src/SimpleStorage.sol:SimpleStorage
```

---

## Getting Testnet Funds

Since Hoodi is a testnet, you'll need testnet ETH:

1. **Check if there's a Hoodi faucet:**
   ```bash
   # Search for Hoodi testnet faucet
   # Usually testnets have Discord channels or websites with faucets
   ```

2. **Alternative: Bridge from another testnet** (if supported)

3. **Request from the community** if it's a private/developer testnet

---

## Useful RPC Commands

### Check your balance

```bash
kubectl port-forward -n ethereum svc/reth 8545:8545 &

curl -X POST http://localhost:8545 \
  -H "Content-Type: application/json" \
  -d '{
    "jsonrpc": "2.0",
    "method": "eth_getBalance",
    "params": ["YOUR_ADDRESS", "latest"],
    "id": 1
  }'
```

### Get block number

```bash
curl -X POST http://localhost:8545 \
  -H "Content-Type: application/json" \
  -d '{
    "jsonrpc": "2.0",
    "method": "eth_blockNumber",
    "params": [],
    "id": 1
  }'
```

### Get gas price

```bash
curl -X POST http://localhost:8545 \
  -H "Content-Type: application/json" \
  -d '{
    "jsonrpc": "2.0",
    "method": "eth_gasPrice",
    "params": [],
    "id": 1
  }'
```

---

## Monitoring Your Transactions

1. **Watch Reth logs:**
   ```bash
   kubectl logs -n ethereum reth-0 -f | grep -E "(tx|transaction)"
   ```

2. **Check transaction status:**
   ```bash
   curl -X POST http://localhost:8545 \
     -H "Content-Type: application/json" \
     -d '{
       "jsonrpc": "2.0",
       "method": "eth_getTransactionReceipt",
       "params": ["YOUR_TX_HASH"],
       "id": 1
     }'
   ```

3. **Monitor in Grafana:**
   - Open your Reth dashboard in Grafana
   - Watch for transaction processing metrics
   - Monitor gas usage and block processing

---

## Troubleshooting

### Node not synced enough

If you get errors about "execution reverted", your node might not be fully synced:

```bash
# Check sync status
curl -X POST http://localhost:8545 \
  -H "Content-Type: application/json" \
  -d '{
    "jsonrpc": "2.0",
    "method": "eth_syncing",
    "params": [],
    "id": 1
  }'
```

### Transaction pending forever

- Check if you have testnet ETH
- Verify gas price is sufficient
- Check Reth logs for errors

### Connection refused

Make sure port-forward is running:
```bash
kubectl port-forward -n ethereum svc/reth 8545:8545
```

---

## Next Steps

Once you successfully deploy and interact with a contract:

1. Try more complex contracts (ERC-20 tokens, NFTs)
2. Monitor gas usage in your dashboards
3. Test RPC performance under load
4. Set up automated testing pipelines
