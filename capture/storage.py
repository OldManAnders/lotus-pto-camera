"""Filesystem image store for captured frames and metadata sidecars.

``FileImageStore`` writes each frame as a PNG with a JSON sidecar below
``<root>/images/<YYYY-MM-DD>/``. Filenames follow
``<timestamp>_<rig>_<camera_config>_<light_config>`` using the record's
``%Y%m%d-%H%M%S`` timestamp.
"""
import json
import os
import time
from typing import Any, Dict, Optional, Tuple

import cv2
import numpy as np

from capture.interfaces import ImageStore
from capture.types import CaptureRecord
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

        The date folder comes from ``record.timestamp``. Write failures are
        logged and reported as ``None`` paths; they are not raised.

        Args:
            img: BGR image to save.
            record: Capture identity supplying the filename tokens.
            metadata: Metadata mapping written as a ``.json`` sidecar.

        Returns:
            Tuple ``(image_path, json_path)``; a path is ``None`` when that
            file could not be written.
        """
        date_folder = time.strftime(
            "%Y-%m-%d", time.strptime(record.timestamp, "%Y%m%d-%H%M%S"))
        folder = os.path.join(self.root, "images", date_folder)
        filename = "{}_{}_{}_{}.png".format(
            record.timestamp, record.rig, record.camera_config,
            record.light_config)
        image_path = os.path.join(folder, filename)
        json_path = os.path.splitext(image_path)[0] + ".json"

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
