"""Port definitions for the LOTUS-PTO capture pipeline.

A rig orchestrates its parts through these abstract interfaces, so the pipeline
never imports pypylon, requests, or the UniFi client. Concrete adapters live in
``capture.camera``, ``capture.microcontroller``, ``capture.psu``, and
``capture.storage``; this module imports none of them.

Adapters return ``None`` or ``False`` on recoverable failure. ``Rig.start()``
is the only place that raises when PSU power-on or camera open fails, and
``Rig.stop()`` is idempotent and best-effort.
"""
import logging
from abc import ABC, abstractmethod
from typing import Any, Dict, List, Optional, Tuple

import numpy as np

from capture.types import CaptureRecord, CaptureStep
from utils.config import Config, RigConfig


class Camera(ABC):
    """A controllable camera."""
    ip: Optional[str]  # IP address, or ``None`` until ``open()`` finds one.

    @abstractmethod
    def open(self) -> bool:
        """Open the device.

        Returns:
            ``True`` when the camera is ready, otherwise ``False``.
        """

    @abstractmethod
    def close(self) -> None:
        """Close the device."""

    @abstractmethod
    def load_config(self, preset: Dict[str, Any]) -> bool:
        """Apply a resolved camera preset.

        Args:
            preset: Parameter mapping from ``Config.get_named_config``.

        Returns:
            ``True`` when the preset was applied, otherwise ``False``.
        """

    @abstractmethod
    def capture_image(self) -> Optional[np.ndarray]:
        """Grab one frame.

        Returns:
            BGR image as a NumPy array, or ``None`` when the grab failed.
        """

    @abstractmethod
    def get_camera_meta(self) -> Dict[str, Any]:
        """Collect the current device settings for the metadata sidecar.

        Returns:
            Mapping such as ``{"settings_actual": {...}}``.
        """


class Microcontroller(ABC):
    """A rig's LED and lens-wiper controller."""

    @abstractmethod
    def is_alive(self) -> bool:
        """Ping the controller.

        Returns:
            ``True`` when the controller answered, otherwise ``False``.
        """

    @abstractmethod
    def set_leds(self, led1: Optional[int] = None,
                 led2: Optional[int] = None,
                 led3: Optional[int] = None) -> Optional[Dict[str, Any]]:
        """Set one or more LED brightness values.

        Args:
            led1: Brightness for LED 1, 0-255.
            led2: Brightness for LED 2, 0-255.
            led3: Brightness for LED 3, 0-255.

        Returns:
            Decoded controller reply, or ``None`` when the request failed.
        """

    @abstractmethod
    def get_status(self) -> Optional[Dict[str, Any]]:
        """Fetch the controller status.

        Returns:
            Decoded status mapping, or ``None`` when the request failed.
        """

    @abstractmethod
    def wipe(self) -> Optional[Dict[str, Any]]:
        """Run the lens wiper.

        Blocks until the sweep finishes.

        Returns:
            Decoded controller reply, or ``None`` when the request failed.
        """

    @abstractmethod
    def read_sensors(self) -> Dict[str, Any]:
        """Read attached sensors.

        Returns:
            Sensor name to reading mapping; empty until the firmware exposes
            sensor data.
        """


class EndpointPSU(ABC):
    """Power control for the camera endpoint."""
    warmup_sec: float  # Wait after power-on before using the camera.

    @abstractmethod
    def power_on(self) -> bool:
        """Power the endpoint on and wait ``warmup_sec``.

        Returns:
            ``True`` when power-on is confirmed, otherwise ``False``.
        """

    @abstractmethod
    def power_off(self) -> bool:
        """Power the endpoint off.

        Returns:
            ``True`` when power-off is confirmed, otherwise ``False``.
        """


class ImageStore(ABC):
    """Persistence for captured frames and their metadata."""

    @abstractmethod
    def save(self, img: np.ndarray, record: CaptureRecord,
             metadata: Dict[str, Any]) -> Tuple[Optional[str], Optional[str]]:
        """Write one frame and its JSON sidecar.

        Args:
            img: BGR image to save.
            record: Capture identity supplying the filename tokens.
            metadata: Metadata mapping written as a ``.json`` sidecar.

        Returns:
            Tuple ``(image_path, json_path)``; a path is ``None`` when that
            file could not be written.
        """


class Rig(ABC):
    """Orchestration facade for one physical rig."""
    name: str  # Rig name.
    config: Config  # Full configuration view.
    settings: RigConfig  # Hardware settings for this rig.
    psu: EndpointPSU  # Endpoint power control.
    camera: Optional[Camera]  # Camera adapter, or ``None``.
    microcontroller: Optional[Microcontroller]  # Adapter, or ``None``.
    logger: logging.LoggerAdapter  # Logger adapter carrying the rig context.

    @abstractmethod
    def start(self) -> None:
        """Power the endpoint and open the configured parts.

        Raises:
            RuntimeError: If PSU power-on or camera open fails.
        """

    @abstractmethod
    def prepare_for_capture(self) -> None:
        """Wipe the lens and record the camera temperature before capturing."""

    @abstractmethod
    def run_capture_sequence(self, steps: List[CaptureStep],
                             capture_delay: int = 0) -> None:
        """Capture and persist every step.

        Args:
            steps: Capture steps to execute in order.
            capture_delay: Seconds to sleep after each capture; ``0`` disables
                the delay.
        """

    @abstractmethod
    def stop(self) -> None:
        """Turn the lights off, close the camera, and power the endpoint off.

        Idempotent and best-effort: teardown failures are logged, not raised.
        """

    @abstractmethod
    def get_named_config(self, kind: str, name: str) -> Dict[str, Any]:
        """Resolve a camera or lighting preset for this rig.

        Args:
            kind: Preset kind: ``camera`` or ``lights``.
            name: Preset name.

        Returns:
            The resolved preset mapping.

        Raises:
            ValueError: If the preset does not exist.
        """
