"""Selection over parsed image records.

``filter_records`` narrows a list of ``ImageRecord`` values by rig, camera
config, lighting config, date, or time. It performs no I/O and touches no
files; ``capture.storage`` produces the records it filters.
"""

import logging
from datetime import date, time
from typing import List, Optional, Tuple

from capture.types import ImageRecord


def filter_records(records: List[ImageRecord],
                   rig: Optional[str] = None,
                   camera_configs: Optional[List[str]] = None,
                   light_configs: Optional[List[str]] = None,
                   date_range: Optional[Tuple[date, date]] = None,
                   time_ranges: Optional[List[Tuple[time, time]]] = None,
                   logger: Optional[logging.Logger] = None,) -> List[ImageRecord]:
    """Filter records by rig, config, date, and time criteria.

    Each argument narrows the result set; arguments left as ``None`` are
    ignored. Filters are applied in the order rig, date, time, camera configs,
    then lighting configs.

    Args:
        records: Records to filter.
        rig: Keep only records for this rig.
        camera_configs: Keep only records whose camera config is in this list.
        light_configs: Keep only records whose lighting config is in this
            list.
        date_range: Inclusive ``(start_date, end_date)`` bounds on the capture
            date.
        time_ranges: Keep records whose capture time falls within any inclusive
            ``(start_time, end_time)`` range.
        logger: Optional logger used to report filtering progress.

    Returns:
        The filtered list of records.
    """

    filtered = list(records)
    if logger:
        logger.info(f"Total records: {len(filtered)}")

    # Filter by camera rig
    if rig is not None:
        filtered = [r for r in filtered if r.rig == rig]
        if logger:
            logger.debug(f"{len(filtered)} fits rig.")

    # Filter by date range
    if date_range is not None:
        start_date, end_date = date_range
        filtered = [r for r in filtered if start_date <= r.timestamp.date() <= end_date]
        if logger:
            logger.debug(f"{len(filtered)} fits the date range. [{start_date} - {end_date}]")

    # Filter by time range
    if time_ranges is not None:
        filtered = [r for r in filtered if any(start_time <= r.timestamp.time() <= end_time for start_time, end_time in time_ranges)]
        if logger:
            logger.debug(f"{len(filtered)} fits the time range. [{' | '.join([f'{x} - {y}' for x,y in time_ranges])}]")

    # Filter by list of camera configs
    if camera_configs is not None:
        allowed = set(camera_configs)
        filtered = [r for r in filtered if r.camera_config in allowed]
        if logger:
            logger.debug(f"{len(filtered)} fits camera configs. [{allowed}]")

    # Filter by list of lighting configs
    if light_configs is not None:
        allowed = set(light_configs)
        filtered = [r for r in filtered if r.light_config in allowed]
        if logger:
            logger.debug(f"{len(filtered)} fits lighting configs. [{allowed}]")

    if logger:
        logger.info(f"Filtered images: {len(filtered)}")

    return filtered
