"""Clients for cardano-wallet (HTTP API and CLI).

All failures raise :class:`WalletError`. Request bodies (which may contain
passphrases or mnemonics) are never logged or included in error messages.
"""

from __future__ import annotations

import copy
import json
import logging
import os
import subprocess
import time
from collections.abc import Sequence
from typing import Any

import pexpect
import requests

PathLike = str | os.PathLike[str]

#: Default timeout (seconds) for HTTP requests to the wallet server.
DEFAULT_HTTP_TIMEOUT = 30.0
#: Values accepted by :meth:`WalletHTTP.join_drep` besides DRep IDs.
DREP_DEFAULT_VOTES = ("abstain", "no_confidence")
_DREP_PREFIXES = ("drep1", "drep_vkh1", "drep_script1")


class WalletError(Exception):
    """A cardano-wallet request or command failed.

    ``status_code`` is the HTTP status (None for CLI errors), ``code`` the
    wallet's error code (e.g. ``"no_such_wallet"``) when it reports one.
    """

    def __init__(
        self, message: str, status_code: int | None = None, code: str | None = None
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code


def _bool(value: bool) -> str:
    return "true" if value else "false"


class WalletHTTP:
    """Client for the cardano-wallet HTTP API.

    The HTTP API has more features than the CLI and is the recommended
    interface. See https://cardano-foundation.github.io/cardano-wallet/api/edge/
    """

    def __init__(
        self,
        wallet_server: str = "http://localhost",
        wallet_server_port: int = 8090,
        timeout: float = DEFAULT_HTTP_TIMEOUT,
    ) -> None:
        self.wallet_url = f"{wallet_server}:{wallet_server_port}/"
        self.timeout = timeout
        self.logger = logging.getLogger(__name__)

    def _request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        body: Any = None,
    ) -> Any:
        """Send a request; return the decoded JSON body (None if empty).

        Raises WalletError on connection errors, timeouts and non-2xx statuses.
        """
        url = f"{self.wallet_url}v2/{path}"
        self.logger.debug("%s %s params=%s", method, url, params)
        headers = {"Accept": "application/json"}
        try:
            r = requests.request(
                method, url, params=params, json=body, headers=headers, timeout=self.timeout
            )
        except requests.RequestException as exc:
            raise WalletError(f"{method} {url} failed: {exc}") from exc
        if not r.ok:
            code = message = None
            try:
                err = r.json()
                code, message = err.get("code"), err.get("message")
            except ValueError:
                pass
            raise WalletError(
                f"{method} {url} -> HTTP {r.status_code}: {message or r.text[:300]}",
                status_code=r.status_code,
                code=code,
            )
        if not r.content:
            return None
        try:
            return r.json()
        except ValueError as exc:
            raise WalletError(f"{method} {url}: response is not JSON: {r.text[:200]}") from exc

    # ---- settings / network ---------------------------------------------------
    def get_settings(self) -> dict:
        """Return the wallet server settings."""
        return self._request("GET", "settings")

    def update_settings(self, smash_source: str) -> None:
        """Set the pool metadata source: ``"none"``, ``"direct"`` or a SMASH server URL."""
        self._request("PUT", "settings", body={"settings": {"pool_metadata_source": smash_source}})

    def get_smash_health(self) -> dict:
        """Get the health status of the active SMASH server."""
        return self._request("GET", "smash/health")

    def get_network_info(self) -> dict:
        """Return network information."""
        return self._request("GET", "network/information")

    def get_network_clock(self, force_ntp_check: bool = False) -> dict:
        """Return the network clock status."""
        return self._request(
            "GET", "network/clock", params={"forceNtpCheck": _bool(force_ntp_check)}
        )

    def get_network_params(self) -> dict:
        """Return the network parameters for the current epoch."""
        return self._request("GET", "network/parameters")

    def get_latest_block_header(self) -> dict:
        """Return the latest block header available at the chain source."""
        return self._request("GET", "blocks/latest/header")

    # ---- wallets ----------------------------------------------------------------
    def create_wallet(
        self,
        name: str,
        recovery_phrase: list[str],
        passphrase: str,
        secondary_phrase: list[str] | None = None,
        address_pool_gap: int = 20,
        restoration_mode: str | None = None,
    ) -> dict:
        """Create or restore a wallet from a recovery phrase.

        ``restoration_mode`` is ``"from_genesis"`` (the server's default: full
        history, slow) or ``"from_tip"`` (new wallet, no history).
        """
        if restoration_mode not in (None, "from_genesis", "from_tip"):
            raise ValueError(f"Invalid restoration_mode: {restoration_mode!r}")
        body: dict[str, Any] = {
            "name": name,
            "mnemonic_sentence": recovery_phrase,
            "passphrase": passphrase,
            "address_pool_gap": address_pool_gap,
        }
        if secondary_phrase:
            body["mnemonic_second_factor"] = secondary_phrase
        if restoration_mode is not None:
            body["restoration_mode"] = restoration_mode
        return self._request("POST", "wallets", body=body)

    def create_wallet_from_key(self, name: str, xpub_key: str, address_pool_gap: int = 20) -> dict:
        """Create or restore a wallet from an account public key (public key + chain code)."""
        body = {"name": name, "account_public_key": xpub_key, "address_pool_gap": address_pool_gap}
        return self._request("POST", "wallets", body=body)

    def rename_wallet(self, wallet_id: str, name: str) -> dict:
        """Change the name of a wallet."""
        return self._request("PUT", f"wallets/{wallet_id}", body={"name": name})

    def update_passphrase(self, wallet_id: str, old_passphrase: str, new_passphrase: str) -> bool:
        """Change a wallet's passphrase. Returns True (raises on failure)."""
        self._request(
            "PUT",
            f"wallets/{wallet_id}/passphrase",
            body={"old_passphrase": old_passphrase, "new_passphrase": new_passphrase},
        )
        return True

    def delete_wallet(self, wallet_id: str) -> None:
        """Delete a wallet."""
        self._request("DELETE", f"wallets/{wallet_id}")

    def get_all_wallets(self) -> list[dict]:
        """Return all wallets known to the wallet server."""
        return self._request("GET", "wallets")

    def get_wallet(self, wallet_id: str) -> dict:
        """Return the wallet with the given ID."""
        return self._request("GET", f"wallets/{wallet_id}")

    def get_wallet_by_name(self, name: str) -> dict:
        """Return the wallet with the given name (case insensitive), or ``{}`` if none."""
        for wallet in self.get_all_wallets():
            if wallet.get("name", "").lower() == name.lower():
                return wallet
        return {}

    def get_balance(self, wallet_id: str) -> tuple[dict, list]:
        """Return (lovelace balance, asset balances) of a wallet."""
        payload = self.get_wallet(wallet_id)
        return payload["balance"]["total"], payload["assets"]["total"]

    def get_utxo_stats(self, wallet_id: str) -> dict:
        """Return the wallet's UTxO distribution statistics."""
        return self._request("GET", f"wallets/{wallet_id}/statistics/utxos")

    def get_utxo_snapshot(self, wallet_id: str) -> dict:
        """Return a snapshot of the wallet's UTxO set."""
        return self._request("GET", f"wallets/{wallet_id}/utxo")

    def get_addresses(self, wallet_id: str) -> list[str]:
        """Return the addresses tracked by the wallet."""
        return [a["id"] for a in self._request("GET", f"wallets/{wallet_id}/addresses")]

    def inspect_address(self, address: str) -> dict:
        """Return information about the structure of an address."""
        return self._request("GET", f"addresses/{address}")

    # ---- transactions -------------------------------------------------------------
    def get_transaction(self, wallet_id: str, tx_id: str) -> dict:
        """Return information about a transaction."""
        return self._request("GET", f"wallets/{wallet_id}/transactions/{tx_id}")

    def get_transactions(self, wallet_id: str) -> list[dict]:
        """List all transactions of a wallet."""
        return self._request("GET", f"wallets/{wallet_id}/transactions")

    def forget_transaction(self, wallet_id: str, tx_id: str) -> None:
        """Forget a pending transaction."""
        self._request("DELETE", f"wallets/{wallet_id}/transactions/{tx_id}")

    def confirm_tx(
        self, wallet_id: str, tx_id: str, timeout: float = 600, pause: float = 5
    ) -> bool:
        """Wait until a transaction is in the ledger (True) or expired (False).

        Raises WalletError on timeout.
        """
        start_time = time.monotonic()
        while True:
            status = self.get_transaction(wallet_id, tx_id).get("status")
            self.logger.info("TX %s status: %s", tx_id, status)
            if status == "in_ledger":
                return True
            if status == "expired":
                return False
            if time.monotonic() - start_time > timeout:
                raise WalletError(f"Timeout waiting for transaction {tx_id} confirmation.")
            time.sleep(pause)

    def get_assets(self, wallet_id: str) -> list[dict]:
        """List all assets that have ever been spendable by the wallet."""
        return self._request("GET", f"wallets/{wallet_id}/assets")

    def get_asset(self, wallet_id: str, policy_id: str, asset_name: str | None = None) -> dict:
        """Return one asset associated with the wallet."""
        path = f"wallets/{wallet_id}/assets/{policy_id}"
        if asset_name:
            path += f"/{asset_name}"
        return self._request("GET", path)

    def estimate_tx_fee(self, wallet_id: str, rx_address: str, quantity: int) -> dict:
        """Estimate the fee for sending ``quantity`` lovelace to ``rx_address``."""
        body = {
            "payments": [
                {"address": rx_address, "amount": {"quantity": int(quantity), "unit": "lovelace"}}
            ],
            "withdrawal": "self",
        }
        return self._request("POST", f"wallets/{wallet_id}/payment-fees", body=body)

    def _post_payment(self, wallet_id: str, body: dict, wait: bool) -> dict:
        payload = self._request("POST", f"wallets/{wallet_id}/transactions", body=body)
        if wait:
            tx_id = payload["id"]
            self.confirm_tx(wallet_id, tx_id)
            return self.get_transaction(wallet_id, tx_id)
        return payload

    def send_lovelace(
        self,
        wallet_id: str,
        rx_address: str,
        quantity: int,
        passphrase: str,
        wait: bool = False,
    ) -> dict:
        """Send ``quantity`` lovelace to ``rx_address``."""
        self.logger.info("Sending %s lovelace to %s", f"{int(quantity):,}", rx_address)
        body = {
            "passphrase": passphrase,
            "payments": [
                {"address": rx_address, "amount": {"quantity": int(quantity), "unit": "lovelace"}}
            ],
            "withdrawal": "self",
        }
        return self._post_payment(wallet_id, body, wait)

    def send_ada(
        self,
        wallet_id: str,
        rx_address: str,
        quantity_ada: float,
        passphrase: str,
        wait: bool = False,
    ) -> dict:
        """Send ``quantity_ada`` ADA to ``rx_address``."""
        lovelace = round(quantity_ada * 1_000_000)
        return self.send_lovelace(wallet_id, rx_address, lovelace, passphrase, wait)

    def minimum_coins(self, wallet_id: str, payments: Sequence[dict]) -> list[int]:
        """Minimum lovelace for each payment output, as computed by the wallet.

        Asks ``payment-fees`` with every ada amount set to zero (the wallet then
        assigns the minimum itself) and returns ``minimum_coins`` in payment order.
        The values come from the current protocol parameters. They can be a
        little above the ledger's exact minimum (the wallet assumes the largest
        encoding of the ADA amount: measured +4 x ``coinsPerUTxOByte`` on
        preview), never below it.
        """
        zeroed = []
        for payment in payments:
            payment = copy.deepcopy(payment)
            payment["amount"] = {"quantity": 0, "unit": "lovelace"}
            zeroed.append(payment)
        fees = self._request(
            "POST",
            f"wallets/{wallet_id}/payment-fees",
            body={"payments": zeroed, "withdrawal": "self"},
        )
        return [int(c["quantity"]) for c in fees["minimum_coins"]]

    def send_tokens(
        self,
        wallet_id: str,
        rx_address: str,
        assets: list[dict],
        passphrase: str,
        lovelace_amount: int = 0,
        wait: bool = False,
    ) -> dict:
        """Send native tokens to ``rx_address``.

        ``assets`` is a list of ``{"policy_id": str, "asset_name": str (hex),
        "quantity": int}``. ``lovelace_amount`` is raised to the minimum the
        wallet requires for the output (see :meth:`minimum_coins`) if it is lower.
        """
        payment = {
            "address": rx_address,
            "amount": {"quantity": int(lovelace_amount), "unit": "lovelace"},
            "assets": assets,
        }
        lovelace_amount = max(int(lovelace_amount), self.minimum_coins(wallet_id, [payment])[0])
        payment["amount"]["quantity"] = lovelace_amount
        self.logger.info(
            "Sending %d unique tokens and %s lovelace to %s",
            len(assets),
            f"{lovelace_amount:,}",
            rx_address,
        )
        body = {"passphrase": passphrase, "payments": [payment], "withdrawal": "self"}
        return self._post_payment(wallet_id, body, wait)

    def send_batch_tx(
        self,
        wallet_id: str,
        payments: list[dict],
        passphrase: str,
        wait: bool = False,
    ) -> dict:
        """Send several payments in one transaction.

        Each payment is ``{"address": str, "amount": {"quantity": int, "unit":
        "lovelace"}, "assets": [...]}`` (``assets`` optional). Amounts below the
        wallet's minimum for the output are raised; the caller's list is not modified.
        """
        prepared = copy.deepcopy(list(payments))
        for payment, minimum in zip(prepared, self.minimum_coins(wallet_id, prepared), strict=True):
            if payment["amount"]["quantity"] < minimum:
                payment["amount"]["quantity"] = minimum
        self.logger.info("Sending batch of %d payments", len(prepared))
        body = {"passphrase": passphrase, "payments": prepared, "withdrawal": "self"}
        return self._post_payment(wallet_id, body, wait)

    def construct_transaction(self, wallet_id: str, payload: dict) -> dict:
        """Construct an unsigned transaction (payments, metadata, minting, delegation, ...).

        See ``POST /wallets/{walletId}/transactions-construct`` in the
        cardano-wallet API documentation for the payload format.
        """
        return self._request("POST", f"wallets/{wallet_id}/transactions-construct", body=payload)

    def sign_transaction(self, wallet_id: str, passphrase: str, tx: str) -> dict:
        """Sign a serialized transaction (e.g. the output of construct_transaction)."""
        return self._request(
            "POST",
            f"wallets/{wallet_id}/transactions-sign",
            body={"passphrase": passphrase, "transaction": tx},
        )

    def decode_transaction(self, wallet_id: str, tx: str) -> dict:
        """Decode a serialized transaction."""
        return self._request(
            "POST", f"wallets/{wallet_id}/transactions-decode", body={"transaction": tx}
        )

    def submit_transaction(self, wallet_id: str, tx: str) -> dict:
        """Submit a signed, serialized transaction."""
        return self._request(
            "POST", f"wallets/{wallet_id}/transactions-submit", body={"transaction": tx}
        )

    def create_migration_plan(self, wallet_id: str, dest_addresses: list[str]) -> dict:
        """Plan migrating the wallet's whole UTxO balance to ``dest_addresses``."""
        return self._request(
            "POST", f"wallets/{wallet_id}/migrations/plan", body={"addresses": dest_addresses}
        )

    def migrate_wallet(self, wallet_id: str, passphrase: str, dest_addresses: list[str]) -> dict:
        """Migrate the wallet's whole UTxO balance to ``dest_addresses``."""
        return self._request(
            "POST",
            f"wallets/{wallet_id}/migrations",
            body={"passphrase": passphrase, "addresses": dest_addresses},
        )

    # ---- staking ---------------------------------------------------------------------
    def list_stake_keys(self, wallet_id: str) -> dict:
        """List the wallet's stake keys and the ADA associated with each."""
        return self._request("GET", f"wallets/{wallet_id}/stake-keys")

    def list_stake_pools(self, lovelace_to_stake: int) -> list[dict]:
        """List known stake pools, ordered by non-myopic member rewards for this stake."""
        return self._request("GET", "stake-pools", params={"stake": int(lovelace_to_stake)})

    def pool_maintenance_actions(self) -> dict:
        """Return the status of stake pool maintenance actions."""
        return self._request("GET", "stake-pools/maintenance-actions")

    def trigger_pool_maintenance(self, action: str) -> None:
        """Trigger a stake pool maintenance action (e.g. ``"gc_stake_pools"``)."""
        self._request(
            "POST", "stake-pools/maintenance-actions", body={"maintenance_action": action}
        )

    def estimate_delegation_fee(self, wallet_id: str) -> dict:
        """Estimate the fee for joining or leaving a stake pool."""
        return self._request("GET", f"wallets/{wallet_id}/delegation-fees")

    def join_stake_pool(self, wallet_id: str, passphrase: str, pool_id: str) -> dict:
        """Delegate the wallet to a stake pool; return the transaction."""
        return self._request(
            "PUT", f"stake-pools/{pool_id}/wallets/{wallet_id}", body={"passphrase": passphrase}
        )

    def join_drep(self, wallet_id: str, passphrase: str, drep: str) -> dict:
        """Delegate the wallet's voting power; return the transaction.

        ``drep`` is a DRep ID (``drep1...``, ``drep_vkh1...``, ``drep_script1...``)
        or ``"abstain"`` / ``"no_confidence"``. Since the Conway era a stake key
        must delegate its vote before rewards can be withdrawn, so wallets that
        never did this fail to send with ``"withdrawal": "self"``.
        """
        if drep not in DREP_DEFAULT_VOTES and not drep.startswith(_DREP_PREFIXES):
            raise ValueError(f"Invalid DRep: {drep!r}")
        return self._request(
            "PUT", f"dreps/{drep}/wallets/{wallet_id}", body={"passphrase": passphrase}
        )

    def quit_staking(self, wallet_id: str, passphrase: str) -> dict:
        """Stop delegating; rewards are withdrawn automatically. Returns the transaction."""
        return self._request(
            "DELETE", f"stake-pools/*/wallets/{wallet_id}", body={"passphrase": passphrase}
        )

    # ---- keys and policies -----------------------------------------------------------
    def create_account_public_key(
        self,
        wallet_id: str,
        index: str,
        passphrase: str,
        format: str = "non_extended",
        purpose: str = "1852H",
    ) -> str:
        """Derive an account public key (wallet must be created from a mnemonic)."""
        return self._request(
            "POST",
            f"wallets/{wallet_id}/keys/{index}",
            body={"passphrase": passphrase, "format": format, "purpose": purpose},
        )

    def get_account_public_key(self, wallet_id: str) -> str:
        """Return the wallet's account public key."""
        return self._request("GET", f"wallets/{wallet_id}/keys")

    def get_public_key(self, wallet_id: str, role: str, index: str) -> str:
        """Return the public key for a role (utxo_external, utxo_internal,
        mutable_account) and derivation index."""
        return self._request("GET", f"wallets/{wallet_id}/keys/{role}/{index}")

    def create_policy_id(self, wallet_id: str, policy_script_template: Any) -> dict:
        """Create a policy ID. Use ``"cosigner#0"`` for a policy signed by this wallet only."""
        return self._request(
            "POST",
            f"wallets/{wallet_id}/policy-id",
            body={"policy_script_template": policy_script_template},
        )

    def create_policy_key(self, wallet_id: str, passphrase: str, hash_format: bool = False) -> str:
        """Create the wallet's policy key (``hash_format=True`` returns its hash)."""
        return self._request(
            "POST",
            f"wallets/{wallet_id}/policy-key",
            params={"hash": _bool(hash_format)},
            body={"passphrase": passphrase},
        )

    def get_policy_key(self, wallet_id: str, hash_format: bool = False) -> str:
        """Return the policy key for derivation index 0 (or its hash)."""
        return self._request(
            "GET", f"wallets/{wallet_id}/policy-key", params={"hash": _bool(hash_format)}
        )


class WalletCLI:
    """Client for the ``cardano-wallet`` command line. Prefer :class:`WalletHTTP`.

    Commands run as argument lists (no shell). Every failure raises WalletError.
    """

    def __init__(
        self,
        path_to_cli: PathLike,
        port: int = 8090,
        network: str = "--mainnet",
        timeout: float = 60.0,
    ) -> None:
        self.cli = str(path_to_cli)
        self.network = network  # kept for compatibility; wallet commands talk to the server
        self.port = int(port)
        self.timeout = timeout
        self.logger = logging.getLogger(__name__)

    def _run(self, args: Sequence[str]) -> str:
        argv = [self.cli, *args]
        self.logger.debug("CMD: %s", argv)
        try:
            proc = subprocess.run(argv, capture_output=True, text=True, timeout=self.timeout)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise WalletError(f"cardano-wallet failed to run: {exc}") from exc
        if proc.returncode != 0:
            first = next((ln for ln in proc.stderr.splitlines() if ln.strip()), "")
            raise WalletError(f"cardano-wallet exited with code {proc.returncode}: {first}")
        return proc.stdout.strip()

    def _run_json(self, args: Sequence[str]) -> Any:
        out = self._run(args)
        try:
            return json.loads(out)
        except json.JSONDecodeError as exc:
            raise WalletError(f"Unparseable cardano-wallet output: {out[:200]}") from exc

    def recovery_phrase_generate(self, size: int = 24) -> str:
        """Generate a recovery (seed) phrase."""
        return self._run(["recovery-phrase", "generate", f"--size={int(size)}"])

    def create_wallet(
        self,
        name: str,
        recovery_phrase: str,
        passphrase: str,
        secondary_phrase: str = " ",
        address_pool_gap: int = 20,
        restoration_mode: str = "from-genesis",
    ) -> None:
        """Create a wallet from a recovery phrase (answers the CLI's interactive prompts).

        ``restoration_mode`` is ``"from-genesis"`` (restore the full history) or
        ``"from-tip"`` (new wallet, no history). Raises WalletError if any prompt
        is not seen. The secrets are typed into the child's terminal only and
        never logged or included in errors.
        """
        if restoration_mode not in ("from-genesis", "from-tip"):
            raise ValueError(f"Invalid restoration_mode: {restoration_mode!r}")
        args = [
            "wallet", "create", "from-recovery-phrase", restoration_mode,
            "--port", str(self.port), "--address-pool-gap", str(int(address_pool_gap)), name,
        ]  # fmt: skip
        self.logger.debug("CMD: %s", [self.cli, *args])
        child = pexpect.spawn(self.cli, args, timeout=10, encoding="utf-8", echo=False)
        step = "start"
        try:
            for label, prompt, answer in (
                ("recovery phrase", "Please enter the .* recovery phrase:", recovery_phrase),
                ("second factor", "Please enter a .* second factor:", secondary_phrase),
                ("passphrase", "Please enter a passphrase:", passphrase),
                ("passphrase confirmation", "Enter the passphrase a second time:", passphrase),
            ):
                step = label
                child.expect(prompt)
                child.sendline(answer)
            step = "confirmation"
            # The server answers after restoring starts; "from-tip" waits for a block.
            child.expect("Ok.", timeout=self.timeout)
        except (pexpect.EOF, pexpect.TIMEOUT) as exc:
            raise WalletError(
                f"Creating wallet {name!r} failed at the {step} prompt ({type(exc).__name__})."
            ) from None
        finally:
            child.close()

    def create_wallet_from_key(self, name: str, xpub_key: str, address_pool_gap: int = 20) -> dict:
        """Create a wallet from an account public key (public key + chain code)."""
        return self._run_json(
            ["wallet", "create", "from-public-key", "--port", str(self.port),
             "--address-pool-gap", str(int(address_pool_gap)), name, xpub_key]
        )  # fmt: skip

    def get_all_wallets(self) -> list[dict]:
        """Return all wallets known to the wallet server."""
        return self._run_json(["wallet", "list", "--port", str(self.port)])

    def get_wallet(self, wallet_id: str) -> dict:
        """Return the wallet with the given ID."""
        return self._run_json(["wallet", "get", "--port", str(self.port), wallet_id])

    def get_wallet_by_name(self, name: str) -> dict:
        """Return the wallet with the given name (case insensitive), or ``{}`` if none."""
        for wallet in self.get_all_wallets():
            if wallet.get("name", "").lower() == name.lower():
                return wallet
        return {}

    def delete_wallet(self, wallet_id: str) -> None:
        """Delete a wallet (raises WalletError if it does not exist)."""
        self._run(["wallet", "delete", "--port", str(self.port), wallet_id])

    def get_balance(self, wallet_id: str) -> float:
        """Return the wallet's total balance (including rewards) in ADA."""
        wallet = self.get_wallet(wallet_id)
        return int(wallet["balance"]["total"]["quantity"]) / 1_000_000

    def get_utxo_stats(self, wallet_id: str) -> dict:
        """Return the wallet's UTxO distribution statistics."""
        return self._run_json(["wallet", "utxo", "--port", str(self.port), wallet_id])

    def get_utxo_snapshot(self, wallet_id: str) -> dict:
        """Return a snapshot of the wallet's UTxO set."""
        return self._run_json(["wallet", "utxo-snapshot", "--port", str(self.port), wallet_id])
