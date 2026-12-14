"""Endpoint PSU adapters for the LOTUS-PTO capture pipeline.

``AlwaysOnEndpointPSU`` models a rig whose camera is always powered;
``UnifiEndpointPSU`` switches a camera's PoE port through the UniFi controller
API, holding its own controller session.
"""
import time
from typing import Any, Dict, Optional

import requests
import urllib3

from capture.interfaces import EndpointPSU
from utils.config import PSUConfig
from utils.logging_config import get_logger

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

# Verification poll: the switch is re-read every _POLL_INTERVAL_SEC until the
# port's poe_enable matches the request, giving up after _VERIFY_TIMEOUT_SEC.
_POLL_INTERVAL_SEC = 2.0
_VERIFY_TIMEOUT_SEC = 60.0


class AlwaysOnEndpointPSU(EndpointPSU):
    """Always-powered endpoint: power commands succeed without switching."""

    def __init__(self, rig: str = "") -> None:
        """Initialize the adapter."""
        self.warmup_sec = 0.0
        self.rig = rig
        self.logger = get_logger(__name__, component="psu", rig=self.rig)

    def power_on(self) -> bool:
        self.logger.debug("Endpoint is always on - skipping power-on", extra={"event": "psu_power_on", "details": {"action": "skipped", "reason": "always_on"}})
        return True

    def power_off(self) -> bool:
        self.logger.debug("Endpoint is always on - skipping power-off", extra={"event": "psu_power_off", "details": {"action": "skipped", "reason": "always_on"}})
        return True


class UnifiEndpointPSU(EndpointPSU):
    """Switch the camera's PoE port through a UniFi controller."""

    def __init__(self, config: PSUConfig, rig: str = "") -> None:
        """Store the PSU settings; no login or network I/O happens here.

        Args:
            config: PSU settings for the rig.
            rig: Rig identifier used for logging context.
        """
        self.config = config
        self.warmup_sec = float(config.warmup_sec)
        self.rig = rig
        self.logger = get_logger(__name__, component="psu", rig=self.rig)
        self._session: Optional[requests.Session] = None
        self._site: str = ""

    def power_on(self) -> bool:
        """Power the endpoint on and wait for ``warmup_sec``.

        Returns:
            ``True`` when the PoE state was verified, otherwise ``False``.
            Transport, authentication, and verification failures are logged and
            reported as ``False``; they are not raised.
        """
        try:
            self._ensure_session()
            powered = self._set_poe(enabled=True)
        except Exception as e:
            # Adapter boundary: transport, auth, and parsing errors all mean
            # "power-on failed"; the rig raises on the False return.
            self.logger.error(f"PSU power-on failed: {e}", extra={"event": "psu_power_on_failure", "details": {"switch": self.config.switch_mac, "port": self.config.port, "error": str(e)}}, exc_info=True)
            return False

        if not powered:
            self.logger.error(f"PSU power-on not verified at {self.config.switch_mac} port {self.config.port}", extra={"event": "psu_power_on_failure", "details": {"switch": self.config.switch_mac, "port": self.config.port}})
            return False

        self.logger.info(f"Powered ON camera endpoint at {self.config.switch_mac} port {self.config.port}", extra={"event": "psu_power_on", "details": {"switch": self.config.switch_mac, "port": self.config.port}})
        if self.warmup_sec > 0:
            self.logger.debug(f"Waiting {self.warmup_sec} seconds for endpoint warm-up", extra={"event": "psu_warmup", "details": {"warmup_sec": self.warmup_sec}})
            time.sleep(self.warmup_sec)
        return True

    def power_off(self) -> bool:
        """Power the endpoint off, best-effort.

        Safe to call more than once and before ``power_on``: when this adapter
        never opened a controller session, it logs a skip and returns ``True``
        without logging in.

        Returns:
            ``True`` when the endpoint is off or was never powered through this
            adapter, otherwise ``False``. Never raises.
        """
        if self._session is None:
            self.logger.debug("Endpoint PSU was never powered on - skipping power-off", extra={"event": "psu_power_off", "details": {"action": "skipped", "reason": "never_powered_on"}})
            return True

        try:
            powered_off = self._set_poe(enabled=False)
        except Exception as e:
            self.logger.error(f"PSU power-off failed: {e}", extra={"event": "psu_power_off_failure", "details": {"switch": self.config.switch_mac, "port": self.config.port, "error": str(e)}}, exc_info=True)
            return False

        if not powered_off:
            self.logger.error(f"PSU power-off not verified at {self.config.switch_mac} port {self.config.port}", extra={"event": "psu_power_off_failure", "details": {"switch": self.config.switch_mac, "port": self.config.port}})
            return False

        self.logger.info(f"Powered OFF camera endpoint at {self.config.switch_mac} port {self.config.port}", extra={"event": "psu_power_off", "details": {"switch": self.config.switch_mac, "port": self.config.port}})
        return True

    def _ensure_session(self) -> None:
        """Log into the controller and resolve the default site, once.

        The session is assigned only after login succeeds, so a failed login
        leaves the adapter in its un-powered state and ``power_off`` stays a
        no-op.

        Raises:
            requests.HTTPError: If the login endpoint responds with an error
                status.
            RuntimeError: If the controller API is inaccessible or exposes no
                site.
        """
        if self._session is not None:
            return

        session = requests.Session()
        session.verify = self.config.verify_ssl
        self.logger.debug(f"Logging into UniFi API at {self.config.host}", extra={"event": "psu_interface", "details": {"host": self.config.host}})

        login = session.post(
            f"{self.config.host}/api/login",
            json={
                "username": self.config.username,
                "password": self.config.password,
            },
        )
        login.raise_for_status()

        sites = session.get(f"{self.config.host}/api/self/sites").json()
        if sites.get("meta", {}).get("rc") != "ok":
            self.logger.error("UniFi login failed - API inaccessible", extra={"event": "psu_interface", "details": {"host": self.config.host}})
            raise RuntimeError(f"UniFi API inaccessible at {self.config.host}")
        if not sites.get("data"):
            raise RuntimeError(f"no UniFi site available at {self.config.host}")

        self._site = sites["data"][0]["name"]
        self._session = session
        self.logger.info("Started session with UniFi API", extra={"event": "psu_interface", "details": {"host": self.config.host}})

    def _get_switch(self) -> Optional[Dict[str, Any]]:
        """Read the configured switch device from the controller.

        Returns:
            The device dictionary for ``config.switch_mac``, or ``None`` when no
            device matches; the miss is logged as ``psu_hardware`` so it stays
            distinct from a rejected port update.
        """
        response = self._session.get(
            f"{self.config.host}/api/s/{self._site}/stat/device").json()
        wanted = self.config.switch_mac.lower()
        for device in response.get("data", []):
            if str(device.get("mac", "")).lower() == wanted:
                return device

        self.logger.error(f"Switch not found: {wanted}", extra={"event": "psu_hardware", "details": {"switch": wanted}})
        return None

    def _set_poe(self, enabled: bool) -> bool:
        """Write the port override for this endpoint and verify the result.

        Args:
            enabled: ``True`` to enable PoE (mode ``"auto"``); ``False`` to
                disable it (mode ``"off"``).

        Returns:
            ``True`` when the switch confirmed the new state, otherwise
            ``False``. Rejections and missing hardware are already logged here.
        """
        poe_mode = "auto" if enabled else "off"
        switch = self._get_switch()
        if switch is None:
            return False

        updated = []
        found = False
        for override in switch.get("port_overrides", []):
            if override.get("port_idx") == self.config.port:
                override["poe_mode"] = poe_mode
                found = True
            updated.append(override)

        if not found:
            updated.append({
                "port_idx": self.config.port,
                "poe_mode": poe_mode,
            })

        self.logger.debug(f"Setting {self.config.switch_mac} P-{self.config.port} to {'On' if enabled else 'Off'}", extra={"event": "psu_control", "details": {"switch": self.config.switch_mac, "port": self.config.port, "action": "on" if enabled else "off"}})
        response = self._session.put(
            f"{self.config.host}/api/s/{self._site}/rest/device/{switch['_id']}",
            json={"port_overrides": updated},
        ).json()

        if response.get("meta", {}).get("rc") != "ok":
            self.logger.error("UniFi controller rejected update", extra={"event": "psu_control_failure", "details": {"switch": self.config.switch_mac, "port": self.config.port}})
            return False

        return self._verify_poe(enabled)

    def _verify_poe(self, enabled: bool) -> bool:
        """Poll the switch until the port's PoE state matches the request.

        Args:
            enabled: The requested PoE state.

        Returns:
            ``True`` when the state was confirmed within
            ``_VERIFY_TIMEOUT_SEC``, otherwise ``False``.
        """
        self.logger.debug("Verifying PoE state change", extra={"event": "psu_control", "details": {"switch": self.config.switch_mac, "port": self.config.port, "action": "verify"}})
        start = time.monotonic()
        while True:
            switch = self._get_switch()
            port = None
            if switch is not None:
                port = next(
                    (p for p in switch.get("port_table", [])
                     if p.get("port_idx") == self.config.port),
                    None,
                )

            if port is None:
                self.logger.error(f"PoE port {self.config.port} not reported by {self.config.switch_mac}", extra={"event": "psu_control_failure", "details": {"switch": self.config.switch_mac, "port": self.config.port}})
                return False

            if bool(port.get("poe_enable")) == enabled:
                self.logger.info(f"Verified: {self.config.switch_mac} P-{self.config.port} to {'On' if enabled else 'Off'}", extra={"event": "psu_control_success", "details": {"switch": self.config.switch_mac, "port": self.config.port, "state": port.get("poe_mode")}})
                return True

            if time.monotonic() - start > _VERIFY_TIMEOUT_SEC:
                self.logger.error(f"PoE verification timed out ({_VERIFY_TIMEOUT_SEC:g}s)", extra={"event": "psu_control_failure", "details": {"switch": self.config.switch_mac, "port": self.config.port, "timeout": _VERIFY_TIMEOUT_SEC}})
                return False

            time.sleep(_POLL_INTERVAL_SEC)
