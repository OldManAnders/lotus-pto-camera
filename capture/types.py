"""Value types shared by the capture pipeline.

``CaptureStep`` describes one requested capture; ``CaptureRecord`` identifies a
captured frame and supplies the tokens of its filename. Both are plain data:
the rig consumes steps, and the image store consumes records.
"""
from dataclasses import dataclass
from typing import Dict, Optional


@dataclass(frozen=True)
class CaptureStep:
    """A single capture request, normalized across the CLI and GUI.

    Attributes:
        camera_config: Name of a camera preset.
        light_config: Lighting name written into the saved filename. A manual
            LED request uses a descriptive placeholder such as
            ``manual-10-20-30``.
        leds: Explicit ``set_leds`` keyword values for manual lighting; when
            ``None`` the LED values are looked up from the lighting preset
            named by ``light_config``.
    """

    camera_config: str
    light_config: str
    leds: Optional[Dict[str, int]] = None


@dataclass(frozen=True)
class CaptureRecord:
    """Identity of one captured frame.

    Attributes:
        timestamp: Capture timestamp in ``%Y%m%d-%H%M%S`` form, shared by the
            filename, the date folder, and the metadata sidecar.
        rig: Rig name.
        camera_config: Camera preset name.
        light_config: Lighting preset name.
    """

    timestamp: str
    rig: str
    camera_config: str
    light_config: str
