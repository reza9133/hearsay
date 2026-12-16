"""A small, patient client for GenLayer Studionet (genlayer-py 0.19.0, Consensus v0.6 fees)."""

import json
import time
import urllib.error
import urllib.request
from dataclasses import dataclass

RPC_GAP_SECONDS = 2.0  # Studionet rate-limits per IP
ATTEMPTS = 5
TRANSIENT = (
    "429", "502", "503", "504", "Bad gateway", "Too Many Requests", "rate limit", "Rate limit",
    "invalid JSON", "timed out", "Connection", "cannot reach", "Internal error",
)


class ChainError(RuntimeError):
    pass


@dataclass
class Tx:
    function: str
    ok: bool = False  # executed and returned
    reverted: bool = False  # executed and raised
    status: str = ""
    note: str = ""
    hash: str = ""
    seconds: float = 0.0


def _get(node, key):
    return node.get(key) if isinstance(node, dict) else getattr(node, key, None)


def execution_outcome(receipt):
    """True: returned. False: raised. None: unknown (for example no consensus).
    Only the leader's final receipt and the top-level result are read: validator receipts can
    hold errors that consensus overruled."""
    consensus = _get(receipt, "consensus_data")
    leaders = _get(consensus, "leader_receipt") if consensus is not None else None
    if isinstance(leaders, (list, tuple)) and leaders:
        text = str(_get(leaders[0], "execution_result") or "").upper()
        if text in ("SUCCESS", "ERROR"):
            return text == "SUCCESS"
    top = _get(receipt, "tx_execution_result_name")
    text = str(getattr(top, "name", top) or "").upper()
    if text in ("FINISHED_WITH_RETURN", "FINISHED_WITH_ERROR"):
        return text == "FINISHED_WITH_RETURN"
    return None


def find_address(node, depth=0):
    if depth > 6:
        return ""
    if isinstance(node, dict):
        for key in ("contract_address", "contractAddress", "created_address", "recipient", "to_address"):
            value = node.get(key)
            if isinstance(value, str) and value.startswith("0x") and len(value) == 42 and int(value, 16):
                return value
        node = list(node.values())
    if isinstance(node, list):
        for value in node:
            found = find_address(value, depth + 1)
            if found:
                return found
    return ""


class Chain:
    def __init__(self, state: dict, names, rpc_url=None, wait_seconds=900):
        try:
            from eth_account import Account
            from genlayer_py import create_account, create_client
            from genlayer_py.chains import studionet
        except ImportError as error:
            raise ChainError("Install the tools first: pip install -r requirements.txt") from error
        self.state = state
        self.wait_seconds = wait_seconds
        self.rpc_url = rpc_url or studionet.rpc_urls["default"]["http"][0]
        self.contract = ""
        self._last_rpc = 0.0
        self.accounts = {}
        keys = state.setdefault("keys", {})
        for name in names:
            if name in keys:
                account = Account.from_key(keys[name])
            else:
                account = create_account()
                raw = account.key.hex()
                keys[name] = raw if raw.startswith("0x") else "0x" + raw
            self.accounts[name] = account
        options = {"chain": studionet, "account": self.accounts[names[0]]}
        if rpc_url:
            options["endpoint"] = rpc_url
        self.client = create_client(**options)
        self.fees_required = self._fee_mode()

    # ---- plumbing ------------------------------------------------------------

    def _throttle(self):
        gap = time.monotonic() - self._last_rpc
        if gap < RPC_GAP_SECONDS:
            time.sleep(RPC_GAP_SECONDS - gap)
        self._last_rpc = time.monotonic()

    def _patiently(self, action):
        for attempt in range(ATTEMPTS):
            self._throttle()
            try:
                return action()
            except Exception as error:
                if attempt == ATTEMPTS - 1 or not any(m in str(error) for m in TRANSIENT):
                    raise
                time.sleep(5 * (attempt + 1))

    def rpc(self, method, params):
        def once():
            body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode()
            request = urllib.request.Request(
                self.rpc_url, data=body,
                headers={"content-type": "application/json", "user-agent": "hearsay-e2e/1.0"},
            )
            try:
                with urllib.request.urlopen(request, timeout=60) as response:
                    payload = json.loads(response.read().decode())
            except urllib.error.HTTPError as error:
                raise ChainError(f"{method}: HTTP {error.code}") from error
            except (urllib.error.URLError, TimeoutError, ValueError) as error:
                raise ChainError(f"{method}: cannot reach {self.rpc_url}: {error}") from error
            if "error" in payload:
                raise ChainError(f"{method}: {payload['error']}")
            return payload.get("result")

        return self._patiently(once)

    def _fee_mode(self):
        """sim_getFeeConfig answers on Studio v0.123+, where every write needs fees."""
        try:
            self.rpc("sim_getFeeConfig", [])
            return True
        except ChainError as error:
            if "-32601" in str(error) or "Method not found" in str(error):
                return False
            raise

    def _wait(self, tx_hash):
        return self.client.wait_for_transaction_receipt(
            transaction_hash=tx_hash, wait_until="finalized", interval=5000,
            retries=max(10, self.wait_seconds // 5),
        )

    def _fees(self, name, function, args, value):
        if not self.fees_required:
            return None
        self._throttle()
        try:  # simulating prices the native transfer that withdraw() emits
            return self.client.estimate_transaction_fees_for_write(
                address=self.contract, function_name=function, account=self.accounts[name],
                args=args, value=value,
            )
        except Exception:  # an expected revert cannot be simulated
            return self._patiently(self.client.estimate_transaction_fees)

    # ---- what the scenario uses ------------------------------------------------

    def address(self, name):
        return self.accounts[name].address

    def balance(self, address):
        return int(self.rpc("eth_getBalance", [address, "latest"]), 16)

    def fund(self, name, wei):
        self.rpc("sim_fundAccount", [self.address(name), wei])

    def now(self):
        return int(time.time())

    def sleep_until(self, timestamp, reason):
        remaining = timestamp - self.now()
        if remaining > 0:
            print(f"    waiting {remaining}s for {reason}", flush=True)
            time.sleep(remaining)

    def read(self, function, args):
        return self._patiently(
            lambda: self.client.read_contract(address=self.contract, function_name=function, args=args)
        )

    def write(self, name, function, args, value=0):
        tx = Tx(function)
        started = time.monotonic()
        try:
            extra = {}
            fees = self._fees(name, function, args, value)
            if fees is not None:
                extra["fees"] = fees
            tx.hash = str(self._patiently(lambda: self.client.write_contract(
                address=self.contract, function_name=function, account=self.accounts[name],
                args=args, value=value, **extra,
            )))
            receipt = self._wait(tx.hash)
            status = _get(receipt, "status_name") or _get(receipt, "status")
            tx.status = str(getattr(status, "name", status))
            outcome = execution_outcome(receipt)
            tx.ok, tx.reverted = outcome is True and "UNDETERMINED" not in tx.status, outcome is False
        except Exception as error:
            tx.note = f"{type(error).__name__}: {error}"[:400]
            tx.reverted = "[EXPECTED]" in str(error)  # some nodes refuse at submission
        tx.seconds = round(time.monotonic() - started, 1)
        return tx

    def deploy(self, name, code):
        extra = {}
        if self.fees_required:
            extra["fees"] = self._patiently(self.client.estimate_transaction_fees)
        tx_hash = str(self._patiently(lambda: self.client.deploy_contract(
            code=code, args=[], account=self.accounts[name], **extra,
        )))
        print(f"    deploy transaction {tx_hash}", flush=True)
        receipt = self._wait(tx_hash)
        if execution_outcome(receipt) is False:
            raise ChainError(f"Deployment {tx_hash} finished with an error. Check the runner header.")
        address = find_address(receipt)
        if not address:
            raise ChainError(
                f"Deployment {tx_hash} finalized but no address was found in the receipt. "
                "Copy it from the explorer and pass --address."
            )
        self.contract = address
        return address
