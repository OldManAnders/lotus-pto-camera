"""Filesystem image store for captured frames and metadata sidecars.

``FileImageStore`` writes each frame as a PNG with a JSON sidecar below
``<root>/images/<YYYY-MM-DD>/``, and ``parse_filename``/``parse_images``/
``parse_metadata_file`` read that layout back into ``ImageRecord`` values.
The filename comes from ``CaptureRecord.stem`` in both directions; the date
folder comes from the record's timestamp.
"""
import json
import logging
import os
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import cv2
import numpy as np

from capture.interfaces import ImageStore
from capture.types import IMAGE_EXTENSIONS, CaptureRecord, ImageRecord
from utils.logging_config import get_logger


class FileImageStore(ImageStore):
    """Store frames and metadata under one output root.

    Attributes:
        root: Root output directory; images go to ``<root>/images/``.
        logger: Logger adapter carrying the ``storage`` component.
    """

    def __init__(self, root: str) -> None:
        """Initialize the store.

        Args:
            root: Root output directory. It is created on the first save, not
                here.
        """
        self.root = os.fspath(root)
        self.logger = get_logger(__name__, component="storage")

    def save(self, img: np.ndarray, record: CaptureRecord,
             metadata: Dict[str, Any]
             ) -> Tuple[Optional[str], Optional[str]]:
        """Write one frame and its JSON sidecar.

        The date folder and filename both come from ``record``. Write failures
        are logged and reported as ``None`` paths; they are not raised.

        Args:
            img: BGR image to save.
            record: Capture identity supplying the filename tokens.
            metadata: Metadata mapping written as a ``.json`` sidecar.

        Returns:
            Tuple ``(image_path, json_path)``; a path is ``None`` when that
            file could not be written.
        """
        folder = os.path.join(self.root, "images",
                              record.timestamp.strftime("%Y-%m-%d"))
        image_path = os.path.join(folder, record.stem + ".png")
        json_path = os.path.join(folder, record.stem + ".json")

        try:
            os.makedirs(folder, exist_ok=True)
            written = cv2.imwrite(image_path, img)
        except (OSError, cv2.error) as exc:
            self.logger.error(f"Failed to save image to {image_path}: {exc}", extra={"event": "image_save_failed", "details": {"path": image_path, "error": str(exc)}})
            return (None, None)
        if not written:
            self.logger.error(f"Failed to save image to {image_path}", extra={"event": "image_save_failed", "details": {"path": image_path}})
            return (None, None)

        try:
            with open(json_path, "w", encoding="utf-8") as handle:
                json.dump(metadata, handle, indent=2)
        except OSError as exc:
            self.logger.error(f"Metadata save failed for {json_path}: {exc}", extra={"event": "metadata_save_failed", "details": {"path": json_path, "error": str(exc)}})
            return (image_path, None)

        self.logger.debug(f"Image saved to {image_path}", extra={"event": "image_saved", "details": {"path": image_path}})
        self.logger.debug(f"Metadata saved to {json_path}", extra={"event": "metadata_saved", "details": {"path": json_path}})
        return (image_path, json_path)


def parse_metadata_file(json_path: Path) -> Optional[Dict[str, Any]]:
    """Load a sidecar JSON metadata file.

    Returns ``None`` rather than raising when the file is missing, unreadable,
    or contains invalid JSON.
    """
    try:
        with open(json_path, "r") as f:
            return json.load(f)
    except (json.JSONDecodeError, FileNotFoundError, PermissionError, OSError):
        return None


def parse_filename(path: Path, logger: Optional[logging.Logger] = None,
                   load_metadata: bool = False) -> Optional[ImageRecord]:
    """Parse a single image path into an ``ImageRecord``.

    Token parsing is delegated to ``CaptureRecord.from_stem``, so the filename
    format has one definition. Files whose names do not parse are logged and
    skipped, not raised.

    Args:
        path: Path to the image file.
        logger: Optional logger used to report skipped files.
        load_metadata: When ``True``, load the matching ``.json`` sidecar into
            the record's ``metadata`` field.

    Returns:
        The parsed record, or ``None`` when the filename cannot be parsed.
    """
    try:
        record = CaptureRecord.from_stem(path.stem)
    except ValueError as exc:
        if logger:
            logger.warning(f"Skipping {path.name}: {exc}")
        return None
    metadata = None
    if load_metadata:
        metadata = parse_metadata_file(path.with_suffix(".json"))
    return ImageRecord(
        timestamp=record.timestamp,
        rig=record.rig,
        camera_config=record.camera_config,
        light_config=record.light_config,
        path=path,
        metadata=metadata)


def parse_images(input_dir: str, extensions: Tuple[str, ...] = IMAGE_EXTENSIONS,
                 logger: Optional[logging.Logger] = None,
                 load_metadata: bool = False) -> List[ImageRecord]:
    """Recursively parse image files under a directory.

    Args:
        input_dir: Directory to search recursively.
        extensions: Accepted filename extensions, compared case-insensitively.
        logger: Optional logger used to report progress and skipped files.
        load_metadata: When ``True``, load each image's ``.json`` sidecar.

    Returns:
        The list of successfully parsed records, in filesystem traversal order.
    """
    input_dir = Path(input_dir)
    records = []
    #Iterate over folder recursively
    matches = input_dir.rglob("*")

    # Process every file
    for path in matches:
        if path.suffix.lower() in extensions:
            record = parse_filename(path, logger=logger, load_metadata=load_metadata)
            if record:
                records.append(record)
    #Sort and return
    if logger:
        logger.info(f"Parsed a total of {len(records)} files")

    return records
