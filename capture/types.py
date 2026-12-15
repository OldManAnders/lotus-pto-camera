"""Value types shared by the capture pipeline and the read-side tools.

``CaptureStep`` describes one requested capture. ``CaptureRecord`` identifies a
captured frame and owns the filename contract in both directions: ``stem``
builds the name and ``from_stem`` reads it back. ``ImageRecord`` adds the file
location and sidecar metadata of a record read from disk. All three are plain
data: the rig consumes steps, and the image store consumes records.
"""
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Optional

TIMESTAMP_FORMAT = "%Y%m%d-%H%M%S-%f"  # ``%f`` renders microseconds
LEGACY_TIMESTAMP_FORMAT = "%Y%m%d-%H%M%S"  # captures written before milliseconds
IMAGE_EXTENSIONS = (".jpg", ".jpeg", ".png", ".bmp", ".gif", ".tif", ".tiff")


def _parse_timestamp(token: str) -> Optional[datetime]:
    """Parse a filename timestamp token in current or legacy form."""
    for fmt in (TIMESTAMP_FORMAT, LEGACY_TIMESTAMP_FORMAT):
        try:
            return datetime.strptime(token, fmt)
        except ValueError:
            continue
    return None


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
    """Identity of one captured frame, and the filename contract.

    ``stem`` builds the image filename and ``from_stem`` reads it back, both
    here, so the capture side and the read side cannot drift apart.

    Attributes:
        timestamp: Capture time. Filenames keep it to millisecond precision.
        rig: Rig name.
        camera_config: Camera preset name.
        light_config: Lighting preset name.
    """

    timestamp: datetime
    rig: str
    camera_config: str
    light_config: str

    @property
    def timestamp_token(self) -> str:
        """Return the timestamp as it appears in the filename.

        Milliseconds are kept so a later rapid-capture mode can tell frames
        apart. ``%f`` renders microseconds, so the last three digits are
        dropped; precision finer than a millisecond is not recoverable from
        the filename.

        Returns:
            The timestamp token, for example ``20261215-104027-453``.
        """
        return self.timestamp.strftime(TIMESTAMP_FORMAT)[:-3]

    @property
    def stem(self) -> str:
        """Return the image filename stem, without extension.

        ``utils.config`` rejects ``_`` in rig and preset names, so the three
        name tokens stay separable when parsed back.

        Returns:
            The stem, for example
            ``20261215-104027-453_rig1_sample10_demoAll``.
        """
        return "_".join((self.timestamp_token, self.rig,
                         self.camera_config, self.light_config))

    @classmethod
    def from_stem(cls, stem: str) -> "CaptureRecord":
        """Rebuild a record from an image filename stem.

        The inverse of ``stem``. Tokens are split on ``_``, which is
        unambiguous because ``utils.config`` rejects ``_`` in rig and preset
        names. Whole-second timestamps from older captures parse too.

        Args:
            stem: Filename stem, without directory or extension.

        Returns:
            The record described by the stem.

        Raises:
            ValueError: If the stem has too few tokens, or its leading token
                is a timestamp in neither format. The message names which.
        """
        token, _, rest = stem.partition("_")
        rig, _, rest = rest.partition("_")
        camera_config, _, light_config = rest.partition("_")
        if not (rig and camera_config and light_config):
            raise ValueError("filename doesn't match expected pattern")
        timestamp = _parse_timestamp(token)
        if timestamp is None:
            raise ValueError("could not parse timestamp")
        return cls(timestamp=timestamp, rig=rig, camera_config=camera_config,
                   light_config=light_config)


@dataclass(frozen=True)
class ImageRecord(CaptureRecord):
    """A parsed image file and its associated capture context.

    Extends ``CaptureRecord`` with the file's location and sidecar metadata;
    the four identity fields and the filename contract come from the base.

    Attributes:
        path: Filesystem path to the image file. Authoritative for the name
            actually on disk: a capture written before the millisecond token
            existed has a whole-second name, so its ``stem`` differs.
        metadata: Sidecar JSON metadata, when loaded.
    """

    path: Path
    metadata: Optional[Dict[str, Any]] = None
