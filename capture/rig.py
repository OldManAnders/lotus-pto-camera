"""Rig composition root and standard orchestration facade.

``StandardRig`` composes a camera, microcontroller, endpoint PSU, and image
store behind the ``Rig`` interface. It owns the capture loop and metadata
assembly; lifecycle calls stay with the entry points. ``build_rig`` is the only
place that chooses concrete adapters from a ``RigConfig``.

Camera and microcontroller parts are optional: a missing or disabled part is
``None``. The PSU is always present, falling back to ``AlwaysOnEndpointPSU``
when the rig has no switchable PSU or PSU control is disabled.
"""
import time
from typing import Any, Dict, List, Optional, Tuple

import numpy as np

from capture.camera import BaslerCamera
from capture.interfaces import (
    Camera,
    EndpointPSU,
    ImageStore,
    Microcontroller,
    Rig,
)
from capture.microcontroller import Rp2350Microcontroller
from capture.psu import AlwaysOnEndpointPSU, UnifiEndpointPSU
from capture.storage import FileImageStore
from capture.types import CaptureRecord, CaptureStep
from utils.config import Config, RigConfig
from utils.logging_config import get_logger

_CAMERA_KINDS = ("camera", "cameras")


class StandardRig(Rig):
    """A rig assembled from concrete part adapters.

    Attributes:
        name: Rig name.
        config: Full configuration view used for preset lookups.
        settings: Hardware settings for this rig.
        psu: Endpoint power control; always present.
        camera: Camera adapter, or ``None`` when the rig has no camera.
        microcontroller: Microcontroller adapter, or ``None`` when absent.
        image_store: Persistence for captured frames and metadata.
        logger: Logger adapter carrying the ``rig`` component.
    """

    FLUSH_ROUNDS = 3
    FLUSH_GRABS = 5
    SCHEMA_VERSION = 2

    def __init__(self, name: str, config: Config, settings: RigConfig,
                 psu: EndpointPSU, camera: Optional[Camera],
                 microcontroller: Optional[Microcontroller],
                 image_store: ImageStore) -> None:
        """Store the parts; no hardware I/O happens here.

        Args:
            name: Rig name.
            config: Full configuration view used for preset lookups.
            settings: Hardware settings for this rig.
            psu: Endpoint power control.
            camera: Camera adapter, or ``None`` when the rig has no camera.
            microcontroller: Microcontroller adapter, or ``None`` when absent.
            image_store: Persistence for captured frames and metadata.
        """
        self.name = name
        self.config = config
        self.settings = settings
        self.psu = psu
        self.camera = camera
        self.microcontroller = microcontroller
        self.image_store = image_store
        self.logger = get_logger(__name__, component="rig", rig=self.name)
        self._stopped = False

    def start(self) -> None:
        """Power the endpoint and open the configured parts.

        The PSU is switched on before the camera opens so the sensor can warm
        up. A microcontroller ping is logged but never fatal.

        Raises:
            RuntimeError: If PSU power-on or camera open fails.
        """
        self._stopped = False
        self.logger.info(f"Starting rig '{self.name}'", extra={"event": "rig_start", "details": {"rig": self.name, "psu": type(self.psu).__name__}})
        if not self.psu.power_on():
            self.logger.error(f"PSU power-on failed for rig '{self.name}'", extra={"event": "rig_start_failed", "details": {"rig": self.name, "part": "psu"}})
            raise RuntimeError(f"PSU power-on failed for rig '{self.name}'")
        if self.camera is not None and not self.camera.open():
            self.logger.error(f"Camera failed to open for rig '{self.name}'", extra={"event": "rig_start_failed", "details": {"rig": self.name, "part": "camera", "ip": self.camera.ip}})
            raise RuntimeError(f"Camera failed to open for rig '{self.name}'")
        if self.microcontroller is not None:
            alive = self.microcontroller.is_alive()
            self.logger.info(f"Microcontroller alive: {alive}", extra={"event": "rig_microcontroller_status", "details": {"rig": self.name, "alive": alive}})
        self.logger.debug(f"Rig '{self.name}' ready", extra={"event": "rig_ready", "details": {"rig": self.name}})

    def prepare_for_capture(self) -> None:
        """Wipe the lens and log the camera temperature before capturing.

        Wiper and temperature failures are logged and capture continues. This
        method never raises.
        """
        if self.microcontroller is not None:
            try:
                reply = self.microcontroller.wipe()
            except Exception as e:
                # Best-effort preparation: a failed wipe must not stop capture.
                self.logger.warning(f"Wiper call failed: {e}", extra={"event": "rig_wiper_failed", "details": {"error": str(e)}})
            else:
                if reply is None:
                    self.logger.warning("Wiper call failed - continuing capture anyway", extra={"event": "rig_wiper_failed", "details": {}})
        self._log_camera_temperature()

    def stop(self) -> None:
        """Turn the lights off, close the camera, and power the endpoint off.

        Idempotent and best-effort: only the first call performs teardown,
        later calls return immediately, and teardown failures are logged, not
        raised.
        """
        if self._stopped:
            self.logger.debug("Rig already stopped", extra={"event": "rig_stop", "details": {"rig": self.name, "action": "skipped"}})
            return
        self._stopped = True
        self.logger.info(f"Stopping rig '{self.name}'", extra={"event": "rig_stop", "details": {"rig": self.name}})
        if self.microcontroller is not None:
            try:
                self.microcontroller.set_leds(0, 0, 0)
            except Exception as e:
                self.logger.error(f"Failed to switch lights off: {e}", extra={"event": "rig_lights_off_failed", "details": {"error": str(e)}})
        if self.camera is not None:
            try:
                self.camera.close()
            except Exception as e:
                self.logger.error(f"Camera close failed: {e}", extra={"event": "rig_camera_close_failed", "details": {"error": str(e)}})
        try:
            if not self.psu.power_off():
                self.logger.error(f"PSU power-off failed for rig '{self.name}'", extra={"event": "rig_psu_power_off_failed", "details": {"rig": self.name}})
        except Exception as e:
            self.logger.error(f"PSU power-off failed: {e}", extra={"event": "rig_psu_power_off_failed", "details": {"error": str(e)}})

    def get_named_config(self, kind: str, name: str) -> Dict[str, Any]:
        """Resolve a camera or lighting preset for this rig.

        The preset model comes from the rig's hardware block: the camera model
        for ``camera`` presets and the microcontroller model for ``lights``
        presets. An absent part returns an empty mapping.

        Args:
            kind: Preset kind: ``camera`` or ``lights``.
            name: Preset name.

        Returns:
            The resolved preset mapping.

        Raises:
            ConfigError: If the preset does not exist.
        """
        is_camera = kind.lower() in _CAMERA_KINDS
        part = (self.settings.camera if is_camera
                else self.settings.microcontroller)
        if part is None:
            return {}
        return self.config.get_named_config(
            "camera" if is_camera else "lights", name, part.model)

    def run_capture_sequence(self, steps: List[CaptureStep],
                             capture_delay: int = 0) -> None:
        """Capture and persist every step.

        For each step: set the lights, load the camera preset, flush the buffer
        so auto-exposure algorithms converge, capture one frame, and save it
        with a sidecar. The caller owns the lifecycle; this method never calls
        ``stop()``.

        Args:
            steps: Capture steps to execute in order.
            capture_delay: Delay in seconds after each saved capture; ``0``
                disables the delay.
        """
        for step in steps:
            timestamp = time.strftime("%Y%m%d-%H%M%S")  # sole ground truth (filename, folder, metadata)
            self.logger.info(f"Capture {step.camera_config}/{step.light_config}", extra={"event": "rig_capture", "details": {"camera_config": step.camera_config, "light_config": step.light_config}})

            requested_light, light_actual = self._apply_lighting(step)
            img, camera_meta, temperature = self._capture_frame(step, requested_light)
            if img is None:
                reason = "no_camera" if self.camera is None else "grab_failed"
                self.logger.error(f"No frame captured for {step.camera_config}/{step.light_config} - skipping save", extra={"event": "rig_capture_failed", "details": {"camera_config": step.camera_config, "light_config": step.light_config, "reason": reason}})
                continue

            metadata = self.build_capture_metadata(
                timestamp=timestamp,
                cam_config_name=step.camera_config,
                light_config_name=step.light_config,
                requested_light=requested_light,
                light_actual=light_actual,
                camera_meta=camera_meta,
                camera_internal_temp=temperature,
                capture_delay_sec=capture_delay)
            record = CaptureRecord(timestamp=timestamp, rig=self.name,
                                   camera_config=step.camera_config,
                                   light_config=step.light_config)
            self.image_store.save(img, record, metadata)

            if capture_delay > 0:
                time.sleep(capture_delay)

    def build_capture_metadata(self, *, timestamp: str, cam_config_name: str,
                               light_config_name: str,
                               requested_light: Dict[str, Any],
                               light_actual: Optional[Dict[str, Any]],
                               camera_meta: Dict[str, Any],
                               camera_internal_temp: Optional[float],
                               capture_delay_sec: int) -> Dict[str, Any]:
        """Assemble the sidecar metadata mapping.

        Args:
            timestamp: Capture timestamp shared by filename and folder.
            cam_config_name: Camera preset name.
            light_config_name: Lighting preset name.
            requested_light: LED values requested for the capture.
            light_actual: LED values reported by the microcontroller.
            camera_meta: Camera settings metadata from the adapter.
            camera_internal_temp: Camera internal temperature in Celsius.
            capture_delay_sec: Inter-capture delay in seconds.

        Returns:
            Metadata mapping with ``schema_version`` 2, including the hardware
            models, PSU type and warm-up, and microcontroller sensors.
        """
        camera_model = (self.settings.camera.model
                        if self.settings.camera is not None else None)
        microcontroller_model = (self.settings.microcontroller.model
                                 if self.settings.microcontroller is not None
                                 else None)
        if isinstance(self.psu, AlwaysOnEndpointPSU):
            psu_type = "always_on"
        elif self.settings.psu is not None:
            psu_type = self.settings.psu.type
        else:
            psu_type = "always_on"
        if self.microcontroller is None:
            microcontroller_sensors = {}
        else:
            try:
                microcontroller_sensors = self.microcontroller.read_sensors()
            except Exception as e:
                # Metadata is assembled after a successful grab; a sensor read
                # failure must not discard the frame.
                self.logger.warning(f"Microcontroller sensor read failed: {e}", extra={"event": "rig_sensor_read_failed", "details": {"error": str(e)}})
                microcontroller_sensors = {}
        return {
            "schema_version": self.SCHEMA_VERSION,
            "capture": {
                "timestamp": timestamp,
                "rig": self.name,
                "ip": self.camera.ip if self.camera is not None else None,
                "camera_config": cam_config_name,
                "camera_model": camera_model,
                "microcontroller_model": microcontroller_model,
                "lighting_config": light_config_name,
                "image_file": "{}_{}_{}_{}.png".format(
                    timestamp, self.name, cam_config_name, light_config_name),
            },
            "camera": {
                "settings_actual": camera_meta.get("settings_actual", {})
            },
            "lighting": {
                "requested_config": light_config_name,
                "requested": requested_light,
                "actual": light_actual
            },
            "sensors": {
                "camera_internal_temp": camera_internal_temp,
                "microcontroller": microcontroller_sensors
            },
            "psu": {
                "type": psu_type
            },
            "pipeline": {
                "psu_warmup_sec": self.psu.warmup_sec,
                "buffer_flushed_grabs": int(self.FLUSH_ROUNDS * self.FLUSH_GRABS),
                "capture_delay_sec": capture_delay_sec
            }
        }

    def _log_camera_temperature(self) -> None:
        """Log the camera's internal temperature; never raises."""
        if self.camera is None:
            return
        try:
            temperature = self.camera.read_temperature()
        except Exception as e:
            self.logger.warning(f"Camera temperature read failed: {e}", extra={"event": "rig_temperature_failed", "details": {"error": str(e)}})
            return
        if temperature is None:
            self.logger.warning("Camera temperature unavailable", extra={"event": "rig_temperature_failed", "details": {}})
            return
        self.logger.debug(f"Camera temperature {temperature}", extra={"event": "rig_temperature", "details": {"celsius": temperature}})

    def _apply_lighting(self, step: CaptureStep
                        ) -> Tuple[Dict[str, Any], Optional[Dict[str, Any]]]:
        """Resolve and apply the lighting for a capture step.

        Explicit ``step.leds`` values win. Otherwise the lighting preset is
        looked up only when a microcontroller exists; camera-only rigs treat
        the light name as a filename token. ``get_status`` failures yield an
        empty actual mapping.

        Args:
            step: Capture step being executed.

        Returns:
            Tuple ``(requested, actual)``; ``actual`` is ``None`` when there is
            no microcontroller.
        """
        if step.leds is not None:
            requested = dict(step.leds)
        elif self.microcontroller is not None:
            requested = self.get_named_config("lights", step.light_config)
        else:
            requested = {}
        if self.microcontroller is None:
            return requested, None
        response = self.microcontroller.set_leds(**requested)
        self.logger.info(f"LEDs set for {step.light_config}", extra={"event": "rig_lights_set", "details": {"config": step.light_config, "led1": response.get("led1") if response else None, "led2": response.get("led2") if response else None, "led3": response.get("led3") if response else None}})
        try:
            actual = self.microcontroller.get_status() or {}
        except Exception:
            actual = {}
        return requested, actual

    def _capture_frame(self, step: CaptureStep,
                       requested_light: Dict[str, Any]
                       ) -> Tuple[Optional[np.ndarray], Dict[str, Any],
                                  Optional[float]]:
        """Load the camera preset, flush the buffer, and grab one frame.

        Args:
            step: Capture step being executed.
            requested_light: Resolved LED values, re-sent every flush round.

        Returns:
            Tuple ``(img_or_None, camera_meta, camera_internal_temp)``. ``img``
            is ``None`` when there is no camera or the final grab failed.
        """
        if self.camera is None:
            return None, {"settings_actual": {}}, None
        preset = self.get_named_config("camera", step.camera_config)
        if not self.camera.load_config(preset):
            self.logger.warning(f"Camera preset '{step.camera_config}' was not fully applied", extra={"event": "rig_camera_config_failed", "details": {"camera_config": step.camera_config}})
        # Re-send the LEDs each round: the microcontroller resets non-zero LEDs
        # after about five seconds, and the repeats let auto-exposure converge.
        for _ in range(self.FLUSH_ROUNDS):
            if self.microcontroller is not None:
                self.microcontroller.set_leds(**requested_light)
            for _ in range(self.FLUSH_GRABS):
                self.camera.capture_image()
        camera_meta = self.camera.get_camera_meta()
        temperature = self.camera.read_temperature()
        return self.camera.capture_image(), camera_meta, temperature


def build_rig(name: str, config: Config, enable_camera: bool = True,
              enable_microcontroller: bool = True, enable_psu: bool = True,
              output_path: str = "./") -> StandardRig:
    """Build the standard rig for ``name``, selecting adapters from config.

    This is the only adapter-selection point in the pipeline. A missing or
    disabled camera or microcontroller block yields ``None``; a missing or
    disabled PSU block yields ``AlwaysOnEndpointPSU``. Constructing the
    adapters performs no hardware I/O.

    Args:
        name: Rig name.
        config: Loaded configuration tree.
        enable_camera: Build the camera adapter when the rig has one.
        enable_microcontroller: Build the microcontroller adapter when the rig
            has one.
        enable_psu: Build the switched PSU adapter when the rig has one.
        output_path: Root output directory for captured images.

    Returns:
        The composed rig.

    Raises:
        ConfigError: If no rig has that name.
    """
    settings = config.get_rig(name)
    if enable_psu and settings.psu is not None:
        psu: EndpointPSU = UnifiEndpointPSU(settings.psu, rig=name)
    else:
        psu = AlwaysOnEndpointPSU(rig=name)
    camera: Optional[Camera] = None
    if enable_camera and settings.camera is not None:
        camera = BaslerCamera(ip=settings.camera.ip, rig=name)
    microcontroller: Optional[Microcontroller] = None
    if enable_microcontroller and settings.microcontroller is not None:
        microcontroller = Rp2350Microcontroller(
            ip=settings.microcontroller.ip,
            port=settings.microcontroller.port,
            rig=name)
    return StandardRig(
        name=name,
        config=config,
        settings=settings,
        psu=psu,
        camera=camera,
        microcontroller=microcontroller,
        image_store=FileImageStore(output_path))
