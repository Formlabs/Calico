#!/usr/bin/env python3
import argparse
import datetime
import logging
import os
import tempfile
import time
from typing import List, NamedTuple, Optional, Tuple
from dataclasses import dataclass
import json
import pathlib

import numpy as np
import serial
import serial.tools.list_ports

# from diesel.jsoninfo.calibration.ZForce import DataPoint, ZForce

# from formlabs.jsoninfo import JsonInfo, JsonInfoError
from formlabs.task_engine.client import Leash

# from formlabs.units import Acceleration_mmps2, Distance_mm, Force_N, Time_s


ACCELERATION_DUE_TO_GRAVITY_mps2 = 9.81
# Path to write to if there was an error writing to the desired path,
# typically because the desired one is read-only. The user can resolve
# the issue and then move the file from the backup location to the
# desired one without needing to rerun the calibration.
CALIBRATION_FILEPATH = pathlib.Path("/data/calibration/ZForce.json")

BRACKET_DISCOVERY_PAUSE_S = 0.2

# GLOBALS
# p = None #type: Leash
# dfs = None #type: NextechDFS


# Helpers
def set_z_force_calibration_to_unity(p: Leash) -> None:
    # this is necessary to get raw sensor readings from the get_sensor_reading interface
    p.MCUSetForceCalibration(0, 1, 0)
    time.sleep(1)  # the task needs a moment to finish


def get_z_force_sensor_reading(p: Leash) -> float:
    return p.MCUGetStatus()["info"]["forceAndPositionReadings"]["zForce"]


# Data
class DataPoint(NamedTuple):
    force_gauge_reading_N: float
    force_sensor_counts: int
    z_position_mm: float

    def to_dict(self) -> dict:
        return {
            "GaugeForce_N": self.force_gauge_reading_N,
            "SensorReading_counts": self.force_sensor_counts,
            "ZPosition_mm": self.z_position_mm,
        }
    
    def from_dict(data: dict):
        """Create a DataPoint from a dictionary."""
        return DataPoint(
            force_gauge_reading_N=data["GaugeForce_N"],
            force_sensor_counts=data["SensorReading_counts"],
            z_position_mm=data["ZPosition_mm"],
        )


class CreationInfo(NamedTuple):
    DataVersion: Optional[str] = None
    Date: datetime.datetime = datetime.datetime.now()
    Operator: str = "User"
    Serial: str = "None"
    SoftwareVersion: str = "0.0.0"

    def to_dict(self) -> dict:
        return {
            "DataVersion": self.DataVersion,
            "Date": self.Date.isoformat(),
            "Operator": self.Operator,
            "Serial": self.Serial,
            "SoftwareVersion": self.SoftwareVersion,
        }


class CalibrationResult(NamedTuple):
    gain_quadratic_N_per_count2: float
    gain_linear_N_per_count: float
    offset_N: float
    squish_direction_press: List[DataPoint]
    squish_direction_release: List[DataPoint]
    peel_direction_press: List[DataPoint]
    peel_direction_release: List[DataPoint]

    def to_dict(self) -> dict:
        return {
            "CreationInfo": CreationInfo().to_dict(),
            "GainQuadratic_N_per_count2": self.gain_quadratic_N_per_count2,
            "GainLinear_N_per_count": self.gain_linear_N_per_count,
            "Offset_N": self.offset_N,
            "SquishDirection": {
                "Press": [dp.to_dict() for dp in self.squish_direction_press],
                "Release": [dp.to_dict() for dp in self.squish_direction_release],
            },
            "PeelDirection": {
                "Press": [dp.to_dict() for dp in self.peel_direction_press],
                "Release": [dp.to_dict() for dp in self.peel_direction_release],
            },
            "version": "0.0.1-6671d0b46"
        }

    def save_to_file(self, path: str):
        """Save the calibration result to a JSON file."""
        try:
            with open(path, "w") as f:
                json.dump(self.to_dict(), f, indent=4)
        except IOError as e:
            raise IOError(f"Error writing to file {path}: {e}")
    
    def from_dict(data: dict):
        """Create a CalibrationResult from a dictionary."""
        return CalibrationResult(
            gain_quadratic_N_per_count2=data["GainQuadratic_N_per_count2"],
            gain_linear_N_per_count=data["GainLinear_N_per_count"],
            offset_N=data["Offset_N"],
            squish_direction_press=[
                DataPoint.from_dict(dp) for dp in data["SquishDirection"]["Press"]
            ],
            squish_direction_release=[
                DataPoint.from_dict(dp) for dp in data["SquishDirection"]["Release"]
            ],
            peel_direction_press=[
                DataPoint.from_dict(dp) for dp in data["PeelDirection"]["Press"]
            ],
            peel_direction_release=[
                DataPoint.from_dict(dp) for dp in data["PeelDirection"]["Release"]
            ]
        )
    
    @classmethod
    def create_from_file(self, path: str):
        """Create a CalibrationResult from a JSON file."""
        try:
            with open(path, "r") as f:
                data = json.load(f)
            return CalibrationResult.from_dict(data)
        except (IOError, json.JSONDecodeError) as e:
            raise IOError(f"Error reading from file {path}: {e}")

# Failures


class CalibrationFailure(Exception):
    def __init__(self, message: str, data: Optional[dict] = None):
        super().__init__(message)
        self.data = data if data is not None else {}


class NextechDFS:
    SEND_LIVE_READING_CMD = b"l"
    SEND_ZERO_GAUGE_CMD = b"z"
    PRODUCT_ID = "0403:6001"

    def __init__(self):
        detected_ports = list(serial.tools.list_ports.grep(self.PRODUCT_ID))
        self.serial = serial.Serial(detected_ports[0].device, baudrate=38400, timeout=1)

    def get_reading(self):
        self.serial.write(self.SEND_LIVE_READING_CMD)
        line = self.serial.readline().decode().split()
        print(f"Raw reading: {line}")
        return float(line[2]) * (-1 if line[1] == "+" else 1)

    def zero_gauge(self):
        self.serial.write(self.SEND_ZERO_GAUGE_CMD)
        time.sleep(1)
        if self.get_reading() == 0:
            logging.debug("Force Gauge Zeroed")
            return
        else:
            logging.debug("Force Gauge not zeroed")
            raise ValueError("Could not Zero the Force Gauge")

    def __enter__(self):
        return self

    def __exit__(self, type, value, traceback):
        self.serial.close()


@dataclass
class ZForceCalibrationArgs:
    device_variant: str
    fit_order: int
    max_reasonable_sensor_counts: int
    min_reasonable_sensor_counts: int
    jump_to_bracket_down_mm: float
    jump_to_bracket_up_mm: float
    max_allowable_press_data_points: int
    max_quadratic_gain_N_per_counts_squared: float
    min_quadratic_gain_N_per_counts_squared: float
    max_linear_gain_N_per_count: float
    min_linear_gain_N_per_count: float
    max_offset_N: float
    min_offset_N: float
    max_permitted_residual_N: float
    bracket_search_max_steps: int
    bracket_search_step_size_mm: float
    data_collection_max_steps: int
    data_collection_step_size_mm: float
    target_peel_force_N: float  # Only used for peel direction
    target_squish_force_N: float  # Only used for squish direction
    force_gauge_deadzone_N: float
    data_sampling_interval_s: float
    number_of_samples_per_data_point: int
    sleep_time_between_steps_s: float


DEFAULT_Z_FORCE_CALIBRATION_ARGS = ZForceCalibrationArgs(
    device_variant="clerk",
    fit_order=2,
    max_reasonable_sensor_counts=8388607,  # 2^23 - 1, max value for a signed 24-bit integer
    min_reasonable_sensor_counts=-8388608,  # -2^23, min value for a signed 24-bit integer
    jump_to_bracket_down_mm=0.5,
    jump_to_bracket_up_mm=5.0,
    max_allowable_press_data_points=100,
    max_quadratic_gain_N_per_counts_squared=100.0,
    min_quadratic_gain_N_per_counts_squared=0.1,
    max_linear_gain_N_per_count=1.0,
    min_linear_gain_N_per_count=0.0,
    max_offset_N=100.0,
    min_offset_N=-100.0,
    max_permitted_residual_N=20.0,
    bracket_search_max_steps=100,
    bracket_search_step_size_mm=0.1,
    data_collection_max_steps=100,
    data_collection_step_size_mm=0.05,
    target_peel_force_N=200.0,
    target_squish_force_N=200.0,
    force_gauge_deadzone_N=1.5,
    data_sampling_interval_s=0.1,
    number_of_samples_per_data_point=3,
    sleep_time_between_steps_s=0.8,
)


def unzip_data(data: List[DataPoint]) -> Tuple[List[float], List[int]]:
    """
    Accepts a list of data point dictionaries and returns the force gauge and sensor data as lists
    """
    force_gauge_readings_N = [data_point.force_gauge_reading_N for data_point in data]
    force_sensor_readings_counts = [
        data_point.force_sensor_counts for data_point in data
    ]

    return force_gauge_readings_N, force_sensor_readings_counts


def calculate_fit(args: ZForceCalibrationArgs, data: list) -> Tuple[float, float, float]:
    """
    :param data: list of data point dictionaries
    :return: tuple of (quadratic coefficient, linear coefficient, offset)

    Calculate the fit for the force sensor for the given data
    Fit is in the form:
    force_N = GainQuadratic_N_per_count2*raw_reading*raw_reading + GainLinear_N_per_count*raw_reading + offset_N
    """
    force_gauge_data, sensor_data = unzip_data(data)
    fit = np.polynomial.polynomial.Polynomial.fit(sensor_data, force_gauge_data, deg=args.fit_order)  # type: ignore
    offset, linear_gain, quadratic_gain = [param for param in fit.convert().coef]
    logging.info(
        f"quadratic gain: {quadratic_gain}, linear gain: {linear_gain}, offset: {offset}"
    )

    return quadratic_gain, linear_gain, offset


def plot_calibration_data(
    calibration_result: CalibrationResult,
    save_path: Optional[str] = None,
    figsize: Tuple[int, int] = (8, 8),
) -> None:

    from matplotlib import pyplot as plt

    fig, (ax1, ax2) = plt.subplots(2, 1, figsize=figsize)
    ax1: plt.Axes
    ax2: plt.Axes

    force_gauge_data, sensor_data = unzip_data(
        calibration_result.squish_direction_press
    )
    ax1.scatter(force_gauge_data, sensor_data, label="Squish Press", color="blue")
    force_gauge_data, sensor_data = unzip_data(
        calibration_result.squish_direction_release
    )
    ax1.scatter(force_gauge_data, sensor_data, label="Squish Release", color="blue", marker="x")
    force_gauge_data, sensor_data = unzip_data(calibration_result.peel_direction_press)
    ax1.scatter(force_gauge_data, sensor_data, label="Peel Press", color="orange")
    force_gauge_data, sensor_data = unzip_data(
        calibration_result.peel_direction_release
    )
    ax1.scatter(force_gauge_data, sensor_data, label="Peel Release", color="orange", marker="x")
    
    all_data_points = (
        calibration_result.squish_direction_press
        + calibration_result.squish_direction_release
        + calibration_result.peel_direction_press
        + calibration_result.peel_direction_release
    )
    _, sensor_data = unzip_data(all_data_points)

    # Generate fitted line
    y_fit = np.linspace(
        min(sensor_data), max(sensor_data), 1000
    )
    x_fit = (
        calibration_result.gain_quadratic_N_per_count2 * y_fit**2
        + calibration_result.gain_linear_N_per_count * y_fit
        + calibration_result.offset_N
    )
    line_equation = (
        f"force(N) = {calibration_result.gain_quadratic_N_per_count2:.3E} * counts^2 + "
        f"{calibration_result.gain_linear_N_per_count:.3E} * counts + "
        f"{calibration_result.offset_N:.3E}"
    )
    # draw equation on the bottom right corner of the plot
    ax1.text(
        0.5,
        0.05,
        line_equation,
        transform=ax1.transAxes,
        fontsize=8,
        verticalalignment="bottom",
        horizontalalignment="center",
        bbox=dict(facecolor='white', alpha=0.5, edgecolor='none'),
    )
    ax1.plot(x_fit, y_fit, color="red", label="Fitted Line", lw=2)

    ax1.set_title("Z Force Calibration Data")
    ax1.set_ylabel("Force Sensor Counts")
    ax1.set_xlabel("Force Gauge Reading (N)")
    ax1.legend()

    # Plot Error
    
    ax2.axhline(0, color='black', lw=0.5, ls='--')
    force_gauge_data, sensor_data = unzip_data(
        calibration_result.squish_direction_press
    )
    residual_N = [
        dp.force_gauge_reading_N
            - (
                calibration_result.gain_quadratic_N_per_count2 * dp.force_sensor_counts**2
                + calibration_result.gain_linear_N_per_count * dp.force_sensor_counts
                + calibration_result.offset_N
            )
        for dp in calibration_result.squish_direction_press
    ]
    ax2.scatter(force_gauge_data, residual_N, color="blue", label="Squish Press")
    
    force_gauge_data, _ = unzip_data(
        calibration_result.squish_direction_release
    )
    residual_N = [
        dp.force_gauge_reading_N
            - (
                calibration_result.gain_quadratic_N_per_count2 * dp.force_sensor_counts**2
                + calibration_result.gain_linear_N_per_count * dp.force_sensor_counts
                + calibration_result.offset_N
            )
        for dp in calibration_result.squish_direction_release
    ]
    ax2.scatter(force_gauge_data, residual_N, color="blue", label="Squish Release", marker="x")
    
    force_gauge_data, _ = unzip_data(
        calibration_result.peel_direction_press
    )
    residual_N = [
        dp.force_gauge_reading_N
            - (
                calibration_result.gain_quadratic_N_per_count2 * dp.force_sensor_counts**2
                + calibration_result.gain_linear_N_per_count * dp.force_sensor_counts
                + calibration_result.offset_N
            )
        for dp in calibration_result.peel_direction_press
    ]
    ax2.scatter(force_gauge_data, residual_N, color="orange", label="Peel Press")
    
    force_gauge_data, _ = unzip_data(
        calibration_result.peel_direction_release
    )
    residual_N = [
        dp.force_gauge_reading_N
            - (
                calibration_result.gain_quadratic_N_per_count2 * dp.force_sensor_counts**2
                + calibration_result.gain_linear_N_per_count * dp.force_sensor_counts
                + calibration_result.offset_N
            )
        for dp in calibration_result.peel_direction_release
    ]
    ax2.scatter(force_gauge_data, residual_N, color="orange", label="Peel Release", marker="x")
    
    ax2.set_ylabel("Force Sensor Residual (N)")
    ax2.set_xlabel("Force Gauge Reading (N)")
    ax2.legend()

    # Save the plot if a path is provided
    if save_path:
        plt.savefig(save_path)
        logging.info(f"Calibration plot saved to {save_path}")

    plt.show()


def run(p: Leash, args: ZForceCalibrationArgs):
    center_point_mm = None
    try:
        failure_list = []  # type: List[Exception]

        set_z_force_calibration_to_unity(p)

        # Sanity check the raw sensor reading
        print("Checking raw sensor reading bounds")
        raw_force_sensor_reading = get_z_force_sensor_reading(p)
        if raw_force_sensor_reading is None:
            raise CalibrationFailure("Failed to read raw sensor reading")

        if not (
            args.min_reasonable_sensor_counts
            <= raw_force_sensor_reading
            <= args.max_reasonable_sensor_counts
        ):
            raise CalibrationFailure(
                "Raw sensor reading out of bounds",
                data=dict(
                    raw_force_sensor_reading=raw_force_sensor_reading,
                    min_reasonable_sensor_counts=args.min_reasonable_sensor_counts,
                    max_reasonable_sensor_counts=args.max_reasonable_sensor_counts,
                ),
            )

        homing = input(
            """Is the Force Gauge jig already installed and Z carriage already in position? 
Enter YES to skip homing or enter NO to home and move to location: """
        )
        if homing.lower() == "no":
            logging.info("Homing Z axis")
            p.RunSettingsFile("HomingZ.json")
            print("Moving down 32 mm from home position")
            p.MCURelativeMove("z", -32)
            input("Please install the force gauge jig and press Enter to continue...")

        input(
            """Connect force gauge to Printer via usbc and turn it on.
             Hit Enter to continue"""
        )
        force_gauge = NextechDFS()

        force_gauge.zero_gauge()

        center_point_mm = p.MCUGetStatus()["info"]["forceAndPositionReadings"][
            "zPosition"
        ]

        # Collect data for squish direction
        logging.info("Collecting data for lower bracket")
        p.MCURelativeMove("z", -args.jump_to_bracket_down_mm)
        lower_bracket_approaching, lower_bracket_retreating = collect_data_for_bracket(
            p, force_gauge, args, is_direction_up=False
        )

        p.MCUAbsoluteMove("z", center_point_mm)
        p.MCURelativeMove("z", args.jump_to_bracket_up_mm)

        logging.info("Collecting data for upper bracket")
        upper_bracket_approaching, upper_bracket_retreating = collect_data_for_bracket(
            p, force_gauge, args, is_direction_up=True
        )

        logging.info("Checking that we don't have too many data points for press")
        if (
            len(lower_bracket_approaching) + len(upper_bracket_approaching)
            > args.max_allowable_press_data_points
        ):
            raise CalibrationFailure(
                "Too many press data points",
                data=dict(
                    total_press_data_points=len(lower_bracket_approaching)
                    + len(upper_bracket_approaching),
                    max_allowable_press_data_points=args.max_allowable_press_data_points,
                ),
            )

        calibration_dataset = upper_bracket_approaching + lower_bracket_approaching
        force_gauge_data, sensor_data = unzip_data(calibration_dataset)

        logging.info("Calculating overall dataset fit")
        try:
            quadratic_gain, linear_gain, offset = calculate_fit(args, calibration_dataset)
        except Exception as e:
            logging.exception(e)
            logging.error("Failed to calculate fit for calibration dataset")
            return CalibrationResult(
                gain_quadratic_N_per_count2=0,
                gain_linear_N_per_count=0,
                offset_N=0,
                squish_direction_press=lower_bracket_approaching,
                squish_direction_release=lower_bracket_retreating,
                peel_direction_press=upper_bracket_approaching,
                peel_direction_release=upper_bracket_retreating,
            )

        logging.info("Validating fit")

        # residuals_N = [
        #     abs(
        #         force_reading
        #         - (
        #             quadratic_gain * sensor_reading * sensor_reading
        #             + linear_gain * sensor_reading
        #             + offset
        #         )
        #     )
        #     for force_reading, sensor_reading in zip(force_gauge_data, sensor_data)
        # ]

        logging.info("Data set passes validation. Saving calibration now.")

        calibration_result = CalibrationResult(
            gain_quadratic_N_per_count2=quadratic_gain,
            gain_linear_N_per_count=linear_gain,
            offset_N=offset,
            squish_direction_press=lower_bracket_approaching,
            squish_direction_release=lower_bracket_retreating,
            peel_direction_press=upper_bracket_approaching,
            peel_direction_release=upper_bracket_retreating,
        )

    finally:
        # Save the calibration data to a file
        if center_point_mm is not None:
            p.MCUAbsoluteMove("z", center_point_mm)
        input(
            "Please remove the calibration equipment from the machine (do NOT unplug the force gauge until the test ends). Press continue when ready."
        )
        logging.info("Done")

    return calibration_result


def read_from_sensors(
    p: Leash, force_gauge: NextechDFS, number_of_samples: int, sample_interval: float
):
    """
    Read a string of raw values from the force sensor and force gauge
    Clean and check data for any failures, then return the averages
    This processing is necessary because the force gauge readings are noisy, particularly at higher force values
    """
    force_gauge_values: List[float] = []
    force_sensor_values: List[float] = []
    for _ in range(number_of_samples):
        force_gauge_value_N = force_gauge.get_reading()

        force_gauge_values.append(force_gauge_value_N)  # type: ignore
        sensor_raw_reading = get_z_force_sensor_reading(p)
        force_sensor_values.append(sensor_raw_reading)

        time.sleep(sample_interval)

    # process data into one clean "point" to avoid skew from outliers
    force_gauge_reading = np.mean(force_gauge_values)
    force_sensor_reading = np.mean(force_sensor_values)

    data_point = DataPoint(
        force_gauge_reading_N=force_gauge_reading,
        force_sensor_counts=int(force_sensor_reading),
        z_position_mm=p.MCUGetStatus()["info"]["forceAndPositionReadings"]["zPosition"],
    )
    return data_point


def collect_data_for_bracket(
    p: Leash,
    force_gauge: NextechDFS,
    args: ZForceCalibrationArgs,
    is_direction_up: bool,
) -> Tuple[List, List]:
    """
    Collect data for the specified bracket
    """
    logging.info("Searching for bracket with small steps")
    steps_taken = 0
    while steps_taken < args.bracket_search_max_steps:
        p.MCURelativeMove(
            "Z", args.bracket_search_step_size_mm * (1 if is_direction_up else -1)
        )
        steps_taken += 1
        time.sleep(BRACKET_DISCOVERY_PAUSE_S)

        force_gauge_value_N = force_gauge.get_reading()

        if abs(force_gauge_value_N) > args.force_gauge_deadzone_N:
            logging.info(
                f"Found bracket - Detected {force_gauge_value_N}N after taking "
                f"{steps_taken} {args.bracket_search_step_size_mm}mm steps"
            )
            # back a search step + a measurement step off of the bracket to position z stage to start measurements
            p.MCURelativeMove(
                "z",
                (args.bracket_search_step_size_mm + args.data_collection_step_size_mm)
                * (-1 if is_direction_up else 1),
            )
            time.sleep(1)  # readings need a moment to settle
            force_gauge_value_N = force_gauge.get_reading()

            # after backing off of the bracket, the force gauge should be reading 0 again
            # if it is not, the jig geometry might not match expectation and we might have started the search for
            # the jig while already in contact with it
            if abs(force_gauge_value_N) > args.force_gauge_deadzone_N:
                raise CalibrationFailure(
                    "Unexpected Non-zero force",
                    data=dict(
                        force_detected_N=force_gauge_value_N,
                        force_gauge_resistance_threshold_N=args.force_gauge_deadzone_N,
                    ),
                )
            break
    else:
        raise CalibrationFailure(
            "Bracket search timeout",
            data=dict(bracket_search_max_steps=args.bracket_search_max_steps),
        )

    logging.info("Collecting readings")
    points_approaching = collect_readings(
        p, force_gauge, args, direction_up=is_direction_up, backing_off_bracket=False
    )

    points_retreating = collect_readings(p, force_gauge, args, direction_up=not is_direction_up, backing_off_bracket=True)  # type: ignore

    return points_approaching, points_retreating


def collect_readings(
    p: Leash,
    force_gauge: NextechDFS,
    args: ZForceCalibrationArgs,
    direction_up: bool,
    backing_off_bracket: bool,
) -> List[DataPoint]:
    """
    Collect an increasing or decreasing list of force and sensor values at different z heights
    :param direction_up: direction we are moving the z stage
    :param backing_off_bracket: if True, we are backing off of the bracket, otherwise we are pressing into it
    """
    points: list = []
    press_or_release = "Release" if backing_off_bracket else "Press"

    if direction_up and press_or_release == "Press":
        direction_key = "PeelDirection"
    elif direction_up and press_or_release == "Release":
        direction_key = "SquishDirection"
    elif not direction_up and press_or_release == "Press":
        direction_key = "SquishDirection"
    elif not direction_up and press_or_release == "Release":
        direction_key = "PeelDirection"

    steps_taken = 0
    while steps_taken < args.data_collection_max_steps:
        # take step, pause, read forces
        p.MCURelativeMove(
            "z", args.data_collection_step_size_mm * (1 if direction_up else -1)
        )
        steps_taken += 1
        time.sleep(args.sleep_time_between_steps_s)
        data_point = read_from_sensors(
            p=p,
            force_gauge=force_gauge,
            number_of_samples=args.number_of_samples_per_data_point,
            sample_interval=args.data_sampling_interval_s,
        )

        # if force gauge value is non-zero, or we are backing off of the bracket, record the data point
        if (
            abs(data_point.force_gauge_reading_N) > args.force_gauge_deadzone_N
            or backing_off_bracket
        ):
            points.append(data_point)
            # self.extra_test_data["data_points"][direction_key][press_or_release].append(data_point)

        # exit when we reach zero force on retreat, or the appropriate target force on approach
        if backing_off_bracket and (
            abs(data_point.force_gauge_reading_N) < args.force_gauge_deadzone_N
        ):
            logging.info("Reached 0 N while backing off bracket")
            break
        elif (
            (not backing_off_bracket)
            and direction_up
            and (abs(data_point.force_gauge_reading_N) > args.target_peel_force_N)
        ):
            logging.info(f"Reached target peel force after {steps_taken} steps")
            break
        elif (
            (not backing_off_bracket)
            and not direction_up
            and (abs(data_point.force_gauge_reading_N) > args.target_squish_force_N)
        ):
            logging.info(f"Reached target squish force after {steps_taken} steps")
            break

    else:
        if backing_off_bracket:
            raise CalibrationFailure(
                "Failed to reach 0 N while backing off bracket",
                data=dict(
                    steps_taken=steps_taken,
                    data_collection_max_steps=args.data_collection_max_steps,
                    data_collection_step_size_mm=args.data_collection_step_size_mm,
                    force_gauge_deadzone_N=args.force_gauge_deadzone_N,
                ),
            )
        else:
            raise CalibrationFailure(
                "Failed to reach target force while approaching bracket",
                data=dict(
                    steps_taken=steps_taken,
                    data_collection_max_steps=args.data_collection_max_steps,
                    data_collection_step_size_mm=args.data_collection_step_size_mm,
                    force_gauge_deadzone_N=args.force_gauge_deadzone_N,
                ),
            )

    return points


if __name__ == "__main__":

    parser = argparse.ArgumentParser(description="Z Force Calibration Tool")
    parser.add_argument(
        "-ip",
        "--ip_address",
        type=str,
        default="localhost",
        help="IP Address of printer. Default is localhost.",
    )
    parser.add_argument(
        "-o",
        "--order",
        type=int,
        default=2,
        choices=[1, 2],
        help="Order of the polynomial fit. (default: 2)",
    )
    parser.add_argument(
        "-a",
        "--apply",
        action="store_true",
        help="Apply the calibration to the printer. If not set, only run the calibration. Either way, the calibration data will be saved to a json file in the current directory.",
    )
    parser.add_argument(
        "-p",
        "--plot",
        action="store_true",
        help="Plot the calibration data after running the calibration and save it to the current directory.",
    )
    parser.add_argument(
        "-i",
        "--input_file",
        type=str,
        default=None,
        help="Path to a JSON file with calibration data to load instead of running the calibration. If provided, the script will skip the calibration process and use the data from this file.",
    )

    args = parser.parse_args()
    
    
    # check that we are not -i and --apply at the same time
    if args.input_file and args.apply:
        raise ValueError("Cannot use --input_file and --apply at the same time. Use one or the other.")

    # Set up logging
    logging.basicConfig(level=logging.INFO)

    args.order = int(args.order)
    if args.order not in [1, 2]:
        raise ValueError("Order must be 1 or 2")

    DEFAULT_Z_FORCE_CALIBRATION_ARGS.fit_order = args.order

    # Save the calibration result to a file
    timestamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    output_file = pathlib.Path.cwd() / f"ZForceCalibration_{timestamp}.json"
    if args.input_file:
        calibration_result = CalibrationResult.create_from_file(args.input_file)
        logging.info(f"Loaded calibration data from {args.input_file}")
    else:
        # Create a Leash instance to communicate with the printer
        logging.info(f"Connecting to printer at {args.ip_address}")
        p = Leash(args.ip_address)
        calibration_result = run(p, DEFAULT_Z_FORCE_CALIBRATION_ARGS)
    calibration_result.save_to_file(output_file)
    logging.info(f"Calibration result saved to {output_file}")
    
    if (args.apply):
        # Apply the calibration to the printer by copying the calibration file to /data/calibration/ZForce.json on the printer
        
        if (args.ip_address == "localhost"):
            calibration_result.save_to_file(CALIBRATION_FILEPATH)
            time.sleep(0.2)
            p.MCUSetForceCalibration()
            logging.info(f"Calibration file saved to {CALIBRATION_FILEPATH} on printer and applied.")
        else:
            # scp the file to the printer
            import subprocess
            subprocess.run(
                ["scp", str(output_file), f"root@{args.ip_address}:{CALIBRATION_FILEPATH}"],
                check=True,
            )
            p.MCUSetForceCalibration()
            logging.info(f"Calibration file copied to {CALIBRATION_FILEPATH} on printer {args.ip_address} and applied.")
        logging.info("Calibration applied to printer.")

    if args.plot:
        plot_calibration_data(calibration_result, save_path=output_file.with_suffix(".png"))
