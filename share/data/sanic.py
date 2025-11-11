#!/usr/bin/env python3
import argparse
import datetime
import logging
from typing import Optional, Tuple
import tempfile
import os
import numpy as np
import json

# from diesel.jsoninfo.calibration import UltrasonicLevelSense
from formlabs.task_engine.client import Leash
from formlabs.units import Distance_mm, Temperature_C

# Requirements:
#  Tank
#  Sanic Sensor

class CreationInfo:
    def __init__(self, operator: str = "", date: datetime.datetime = None, serial: str = "") -> None:
        self.operator = operator
        self.date = date if date else datetime.datetime.utcnow()
        self.serial = serial

    def to_dict(self) -> dict:
        return {
            "DataVersion": None,
            "Date": self.date.isoformat(),
            "Operator": self.operator,
            "Serial": self.serial,
            "SoftwareVersion": "0.0.0",
        }

class UltrasonicLevelSense:

    def __init__(self) -> None:
        self.creation_info = CreationInfo()
        self.sanic_distance_to_film_plane_mm = Distance_mm(0.0)
        self.calibration_temp_C = Temperature_C(0.0)
        self.version = "0.0.0"

    def to_dict(self) -> dict:
        return {
            "CalibrationTemp_C": self.calibration_temp_C,
            "CreationInfo": self.creation_info.to_dict(),
            "SanicDistanceToFilmPlane_mm": self.sanic_distance_to_film_plane_mm,
            "version": self.version,
        }
    
    def write_to_file(self, path: str) -> None:
        """Write the UltrasonicLevelSense object to a JSON file."""
        try:
            with open(path, 'w') as f:
                json.dump(self.to_dict(), f, indent=4, default=str)
        except IOError as e:
            raise Exception(f"Error writing to file {path}: {e}")


# Find the Height of the Sensor
DEFAULT_NUMBER_OF_SAMPLES = 30
DEFAULT_SANIC_STDDEV = 0.5
DEFAULT_ACCEPTABLE_CAL_TEMP = (Temperature_C(20.0), Temperature_C(30.0))

# Path to write to if there was an error writing to the desired path,
# typically because the desired one is read-only. The user can resolve
# the issue and then move the file from the backup location to the
# desired one without needing to rerun the calibration.
BACKUP_FILEPATH = os.path.join(tempfile.gettempdir(), "UltrasonicLevelSense.json")


class CustomFormatter(
    argparse.RawDescriptionHelpFormatter, argparse.ArgumentDefaultsHelpFormatter
):
    """This combines the features of RawDescriptionHelpFormatter and
    ArgumentDefaultsHelpFormatter
    """

    pass


def find_ultrasonic_value(
    leash: Leash,
    num_samples: int,
    std_dev: float,
    cal_temp: Tuple[Temperature_C, Temperature_C],
    operator: str,
) -> UltrasonicLevelSense:
    sanic_measurements_mm = []
    temp_measurements_C = []

    for i in range(num_samples):
        # TODO
        reading = leash.MCUGetStatus()["info"]['sanicStatus']
        logging.debug(reading)
        sanic_measurements_mm.append(reading['distanceUm']/1000)
        temperature_C = Temperature_C(reading["temperatureMC"] / 1000)
        if not cal_temp[0] <= temperature_C <= cal_temp[1]:
            logging.error(
                "Temperature {:.1f} C outside of range {:.1f} to {:.1f} C".format(
                    temperature_C, cal_temp[0], cal_temp[1]
                )
            )
            raise Exception("Current Temperature is outside the acceptable range")
        temp_measurements_C.append(temperature_C) #TODO: change units?

    if np.std(sanic_measurements_mm) > std_dev:
        raise Exception("Outside the Standard Deviation")
    final_ultrasonic_value_mm = np.mean(sanic_measurements_mm)
    calibration_temp_c = np.mean(temp_measurements_C)

    printer_serial = ""
    try:
        # TODO: implement a better way of getting the printer's serial name
        printer_serial = leash.ExecuteScript("hostname", capture_output=True).strip()
    except Exception as err:
        logging.warning("Unable to determine printer serial name: {!r}".format(err))

    logging.info(
        "Tank bottom to Sensor distance is {:.1f} mm".format(final_ultrasonic_value_mm)
    )
    ultrasonic_level_sense = UltrasonicLevelSense()
    ultrasonic_level_sense.creation_info.operator = operator
    ultrasonic_level_sense.creation_info.date = datetime.datetime.utcnow()
    ultrasonic_level_sense.creation_info.serial = printer_serial
    ultrasonic_level_sense.sanic_distance_to_film_plane_mm = Distance_mm(
        abs(final_ultrasonic_value_mm)
    )
    ultrasonic_level_sense.calibration_temp_C = Temperature_C(abs(calibration_temp_c))
    ultrasonic_level_sense.version = "0.0.0"
    return ultrasonic_level_sense


def write_to_file(
    calibration: UltrasonicLevelSense,
    path: str,
    backup_path: Optional[str] = None,
) -> str:
    """Write the given JsonInfo object to the given path
    If there is a problem writing to the path, for instance because it
    is read-only, and a backup path is specified, write to that instead.
    If no backup path is specified, re-raise the exception.
    Return the actual path written to.
    """
    try:
        calibration.write_to_file(path)
    except Exception:
        if backup_path is None:
            raise
        logging.exception("Error while trying to write to {}".format(path))
        path = backup_path
        calibration.write_to_file(path)
        logging.warning("Wrote to {} instead".format(path))
        logging.warning(
            "Resolve the issue and then move the file to the desired location"
        )
    else:
        logging.info("Wrote to {}".format(path))
    return path


description = "Calibrate the Ultrasonic Level Sense Film Plane distance"
epilog = """
This script requires an empty tank and an Ultrasonic Level Sense Board.
You can run this script on a remote printer by logging in via ssh. Or you can
run it locally and connect to a remote printer using the --printer option.
When it's done, it will write the value to a JSON file.
"""


def main() -> None:
    parser = argparse.ArgumentParser(
        description=description,
        epilog=epilog,
        formatter_class=CustomFormatter,
    )
    parser.add_argument(
        "-p",
        "--printer-ip",
        default="localhost",
        help="""IP address of printer if running this script on your computer. If
                running this script on the printer itself, leave this out.""",
    )
    parser.add_argument(
        "-o",
        "--output-file",
        help="Path where new calibration will be saved.",
    )
    parser.add_argument(
        "-n",
        "--num-samples",
        type=int,
        default=DEFAULT_NUMBER_OF_SAMPLES,
        help="""Number of Distance samples to take for averaging.""",
    )
    parser.add_argument(
        "--max-sanic-stddev",
        type=float,
        default=DEFAULT_SANIC_STDDEV,
        help="""Maximum Acceptable Standard Deviation in Sanic Values""",
    )
    parser.add_argument(
        "--acceptable-temp",
        nargs="*",
        type=float,
        default=DEFAULT_ACCEPTABLE_CAL_TEMP,
        help="""Acceptable Calibration Temperature for Sanic""",
    )
    parser.add_argument(
        "-v",
        "--verbose",
        action="store_true",
        help="Enable debug log messages.",
    )

    args = parser.parse_args()

    level = logging.INFO
    if args.verbose:
        level = logging.DEBUG
    logging.basicConfig(
        level=level,
        format="%(asctime)s.%(msecs)03d %(levelname)s %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    if args.output_file is None:
        if args.printer_ip == "localhost":  # We are running on the printer
            args.output_file = "/data/calibration/UltrasonicLevelSense.json"
        else:  # We are running on a puter
            args.output_file = "UltrasonicLevelSense.json"
        logging.info("Setting output filepath to {}".format(args.output_file))

    leash = Leash(args.printer_ip)

    ultrasonic_level_sense_calibration = find_ultrasonic_value(
        leash=leash,
        num_samples=args.num_samples,
        std_dev=args.max_sanic_stddev,
        cal_temp=args.acceptable_temp,
        operator="user",
    )
    write_to_file(ultrasonic_level_sense_calibration, args.output_file, BACKUP_FILEPATH)


if __name__ == "__main__":
    main()
