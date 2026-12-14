"""Run a series of image captures for the LOTUS-PTO camera rig.

The script runs a set of camera and lighting preset pairs on one rig through
the ``StandardRig`` facade. Camera and lighting presets are looked up by name in
the ``config/`` tree. To acquire from several rigs, execute this script once per
camera setup.
"""
import argparse
import os
import sys

from capture.rig import build_rig
from capture.types import CaptureStep
from utils.config import load_config
from utils.logging_config import configure_logging


# RUN AS CLI
if __name__ == "__main__":
    parser = argparse.ArgumentParser("LOTUS-PTO Camera Rig capture")
    parser.add_argument('rig', help="Choice of camera to capture from")
    parser.add_argument('--config', default="./config", type=str, help="path to the config directory")
    parser.add_argument('-c', nargs=2, action='append', help="Provide the name of a camera preset followed by the name of a lighting preset (see the config camera and lighting presets)")
    parser.add_argument('--output_path', type=str, default="/home/aau/lotus-data/")
    parser.add_argument('--disable-camera', action="store_true", default=False, help="Disable camera capture")
    parser.add_argument('--disable-microcontroller', action="store_true", default=False, help="Disable microcontroller calls")
    parser.add_argument('--disable-psu', action="store_true", default=False, help="Disable PSU control (assume camera already powered)")
    parser.add_argument('--log_level', default="debug", help="Level of verbosity of the logger")
    parser.add_argument('--log-file', dest="log_file", default=None, help="Path to daily CSV log file")
    parser.add_argument('--run-id', dest="run_id", default="", help="Run correlation id (defaults to LOTUS_RUN_ID env)")
    parser.add_argument('--capture_delay', default=1, type=int, help="Delay between captures")
    args = parser.parse_args()

    # Load config and configure logging before building the rig so every
    # adapter logger carries the run and rig context.
    config = load_config(args.config)
    configure_logging(
        level=args.log_level,
        logfile=args.log_file,
        run_id=args.run_id or os.environ.get("LOTUS_RUN_ID", ""),
        rig=args.rig,
    )

    rig = build_rig(
        args.rig,
        config,
        enable_camera=not args.disable_camera,
        enable_microcontroller=not args.disable_microcontroller,
        enable_psu=not args.disable_psu,
        output_path=args.output_path,
    )

    # Default to a single default/default capture when none are provided
    if args.c is None:
        args.c = [["default", "default"]]
        rig.logger.warning("No configs provided - using default/default", extra={"event": "config_parsing", "details": {}})

    # Build normalized capture steps from the requested config pairs
    steps = [
        CaptureStep(camera_config=cam_config_name, light_config=light_config_name)
        for cam_config_name, light_config_name in args.c
    ]

    try:
        rig.logger.info(f"Routine started on {rig.name}", extra={"event": "routine_start", "details": {"rig": rig.name}})
        # Start
        rig.start()

        # Prepare capture
        rig.prepare_for_capture()

        # Run the shared capture pipeline
        rig.run_capture_sequence(steps, capture_delay=args.capture_delay)

        rig.logger.info(f"Routine completed on {rig.name}", extra={"event": "routine_done", "details": {"rig": rig.name}})
    except KeyboardInterrupt:
        rig.logger.warning("Capture interrupted by user (Ctrl-C)", extra={"event": "interrupted", "details": {}})
        sys.exit(130)
    except Exception as e:
        rig.logger.error(f"Aborting: {e}", extra={"event": "abort", "details": {"error": str(e)}}, exc_info=True)
        sys.exit(1)
    finally:
        rig.stop()

    sys.exit(0)
