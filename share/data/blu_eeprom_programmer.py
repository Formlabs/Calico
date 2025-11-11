#!/usr/bin/env python3
import struct
import threading
import time
from pprint import pformat
from typing import List

from smbus2 import SMBus
from diesel.hardware.drivers.eeprom.m24m01 import M24M01
from diesel.hardware.drivers.eeprom.m24c02 import M24C02
from formlabs.hardware.eeprom.data_format.fletcher32 import fletcher32
from dataclasses import dataclass, astuple, asdict, field
import argparse


# There are multiple BLU RO versions, but they're safe to interpret using this format
# BLU RO and RW formats are defined in
# https://docs.google.com/spreadsheets/d/1ENzbCR3KAyuQ8TrNij73dB3COnoknA4BlRVD6nGAXkM/
BLU_EEPROM_RO_STRUCT = struct.Struct("< B I 27s I f f H ? ? 4s")
BLU_EEPROM_RO_HEADER_SIZE = 5


@dataclass
class BLU_EEPROM_RO_DATA:

    data_version: int = 3
    crc: int = 0
    serial_number: bytes = b""
    date_of_manufacture_epoch_s: int = 0
    mean_irradiance: float = 10.0
    wavelength: float = 405
    panel_layout_revision: int = 0x04
    burned_in: bool = False
    irradiance_calibrated_by_gantry: bool = False
    reserved: bytes = b""

    def from_bytes(self, input_bytes: bytes) -> None:
        (
            self.data_version,
            self.crc,
            self.serial_number,
            self.date_of_manufacture_epoch_s,
            self.mean_irradiance,
            self.wavelength,
            self.panel_layout_revision,
            self.burned_in,
            self.irradiance_calibrated_by_gantry,
            self.reserved,
        ) = BLU_EEPROM_RO_STRUCT.unpack(input_bytes[: BLU_EEPROM_RO_STRUCT.size])

    def to_bytes(self) -> bytes:
        return BLU_EEPROM_RO_STRUCT.pack(*astuple(self))

    def get_size(self) -> int:
        return BLU_EEPROM_RO_STRUCT.size

    def is_checksum_valid(self) -> bool:
        body = self.to_bytes()[BLU_EEPROM_RO_HEADER_SIZE:]
        return fletcher32(body) == self.crc

    def set_checksum(self) -> None:
        body = self.to_bytes()[BLU_EEPROM_RO_HEADER_SIZE:]
        self.crc = fletcher32(body)

    def __str__(self) -> str:
        return pformat(asdict(self), sort_dicts=False)


BLU_EEPROM_RW_STRUCT_V0 = struct.Struct("< B I 11s")
LED_FLUENCE_CNT = 1 # Now set to 1 to support downsized eeprom.  
BLU_led_fluence = struct.Struct(f"< {LED_FLUENCE_CNT}f")
BLU_EEPROM_RW_STRUCT_V1 = struct.Struct(f"< B I {BLU_led_fluence.size}s 11s")
BLU_EEPROM_RW_HEADER_SIZE = 5


@dataclass
class BLU_EEPROM_RW_DATA:

    data_version: int = 17
    crc: int = 0
    LEDFluence_mJpcm2: List[float] = field(default_factory=list)
    reserved: bytes = b""

    def from_bytes(self, input_bytes: bytes) -> None:
        version = input_bytes[0]
        if version == 0:
            (
                self.data_version,
                self.crc,
                self.reserved,
            ) = BLU_EEPROM_RW_STRUCT_V0.unpack(
                input_bytes[: BLU_EEPROM_RW_STRUCT_V0.size]
            )
        else:
            (
                self.data_version,
                self.crc,
                LEDFluence_bytes,
                self.reserved,
            ) = BLU_EEPROM_RW_STRUCT_V1.unpack(
                input_bytes[: BLU_EEPROM_RW_STRUCT_V1.size]
            )
            self.LEDFluence_mJpcm2 = BLU_led_fluence.unpack(LEDFluence_bytes)

    def to_bytes(self) -> bytes:
        if self.data_version == 0:
            return BLU_EEPROM_RW_STRUCT_V0.pack(
                self.data_version, self.crc, self.reserved
            )
        LEDFluence_bytes = BLU_led_fluence.pack(*self.LEDFluence_mJpcm2)
        return BLU_EEPROM_RW_STRUCT_V1.pack(
            self.data_version, self.crc, LEDFluence_bytes, self.reserved
        )

    def get_size(self) -> int:
        if self.data_version == 0:
            return BLU_EEPROM_RW_STRUCT_V0.size
        return BLU_EEPROM_RW_STRUCT_V1.size

    def is_checksum_valid(self) -> bool:
        body = self.to_bytes()[BLU_EEPROM_RW_HEADER_SIZE:]
        return fletcher32(body) == self.crc

    def set_checksum(self) -> None:
        body = self.to_bytes()[BLU_EEPROM_RW_HEADER_SIZE:]
        self.crc = fletcher32(body)

    def __str__(self) -> str:
        avg_led_fluence = None
        if self.data_version > 0:
            # Show the average LED on-time instead of the full list
            selected_led_times = [
                t for t in self.LEDFluence_mJpcm2 if t != 0 and t != 0xFFFFFFFF
            ]
            if len(selected_led_times) > 0:
                avg_led_fluence = sum(selected_led_times) / len(selected_led_times)
        dict_form = asdict(self)
        # del dict_form["LEDFluence_mJpcm2"]
        dict_form["average_LEDFluence_mJpcm2"] = avg_led_fluence
        return pformat(dict_form, sort_dicts=False)


class BLU_EEPROM:
    def __init__(self) -> None:
        # BLU EEPROM Init
        self.eeprom_lock = threading.Lock()
        self.eeprom_addresses = [0x56]
        self.eeprom_types = [M24C02]
        self.eeprom_bus = SMBus("/dev/i2c-2")
        for addr, typeClass in zip(self.eeprom_addresses, self.eeprom_types):
            try:
                self.eeprom = typeClass(addr, self.eeprom_bus, self.eeprom_lock)
                self.eeprom.read_mem_address(0, 84)
                print(f"EEPROM found at address {addr}")
                break
            except OSError:
                continue
        else:
            raise OSError("BLU EEPROM not found")

        self.ro_data = BLU_EEPROM_RO_DATA()
        self.rw_data_0 = BLU_EEPROM_RW_DATA()
        self.rw_data_1 = BLU_EEPROM_RW_DATA()

    def read(self) -> None:
        """Read EEPROM and fill data"""
        total_size = (
            self.ro_data.get_size()
            + self.rw_data_0.get_size()
            + self.rw_data_1.get_size()
        )
        try:
            print(f"Reading {total_size} bytes")
            read_bytes = self.eeprom.read_mem_address(0x00, total_size)
        except OSError as e:
            raise Exception("BLU EEPROM not found") from e

        except UnicodeDecodeError as e:
            print("BLU EEPROM not programmed")
            raise e

        try:
            self.ro_data.from_bytes(read_bytes)
            read_bytes = read_bytes[self.ro_data.get_size() :]

            self.rw_data_0.from_bytes(read_bytes)
            read_bytes = read_bytes[self.rw_data_0.get_size() :]

            self.rw_data_1.from_bytes(read_bytes)
            read_bytes = read_bytes[self.rw_data_1.get_size() :]
        except Exception as e:
            print("Failed to decode data")
            raise e

        self._validate_checksum()

    def write_ro(self) -> None:
        bytes_to_write = self.ro_data.to_bytes()
        print(f"Writing bytes {bytes_to_write!r} at {0}")
        self.eeprom.write_mem_address(0x00, bytes_to_write)

    def write_rw_0(self) -> None:
        bytes_to_write = self.rw_data_0.to_bytes()
        offset = self.ro_data.get_size()
        print(f"Writing bytes {bytes_to_write!r} at offset {offset}")
        self.eeprom.write_mem_address(offset, bytes_to_write)

    def write_rw_1(self) -> None:
        bytes_to_write = self.rw_data_1.to_bytes()
        offset = self.ro_data.get_size() + self.rw_data_0.get_size()
        print(f"Writing bytes {bytes_to_write!r} at offset {offset}")
        self.eeprom.write_mem_address(offset, bytes_to_write)

    def _set_checksum(self) -> None:
        self.ro_data.set_checksum()
        self.rw_data_0.set_checksum()
        self.rw_data_1.set_checksum()

    def _validate_checksum(self) -> bool:
        ro_valid = self.ro_data.is_checksum_valid()
        rw_0_valid = self.rw_data_0.is_checksum_valid()
        rw_1_valid = self.rw_data_1.is_checksum_valid()

        if not ro_valid:
            print(f"Invalid Checksum in RO partition, {self.ro_data.crc}")
        else:
            print("RO partition Checksum OK")

        if not rw_0_valid:
            print(f"Invalid Checksum in RW_0 partition, {self.rw_data_0.crc}")
        else:
            print("RW_0 partition Checksum OK")

        if not rw_1_valid:
            print(f"Invalid Checksum in RW_1 partition, {self.rw_data_1.crc}")
        else:
            print("RW_1 partition Checksum OK")

        return ro_valid and rw_0_valid and rw_1_valid

    def __str__(self) -> str:
        return "\n".join(
            (
                "EEPROM PARTITION RO:",
                str(self.ro_data),
                "",
                "EEPROM PARTITION RW_0:",
                str(self.rw_data_0),
                "",
                "EEPROM PARTITION RW_1:",
                str(self.rw_data_1),
            )
        )


if __name__ == "__main__":

    parser = argparse.ArgumentParser(
        prog="BLU EEPROM Utility for Data Version 1",
        description="""Tool to interact with the BLU EEPROM
use one of the following flags: -r -w -i to read to, write from, or initialize the EEPROM.

Example: "-r all" to read all partitions
"-w all" to erase all partitions
"-i ro" to initialize read-only partition
""",
    )

    parser.add_argument(
        "-r",
        "--read",
        choices=["all", "ro", "rw"],
        default=None,
        help="""
            Reads the specified EEPROM partition and prints out interpreted data,
            optionally specify a file path with -f option to save partition contents as
            bin file
        """,
    )

    parser.add_argument(
        "-w",
        "--write",
        choices=["all", "ro", "rw"],
        default=None,
        help="""
            Writes or erases the specified EEPROM partition, specify the bin file that
            will be written with the -f option. If no -f option is passed, the partition
            will be overwritten with 0x00
        """,
    )

    parser.add_argument(
        "-i",
        "--initialize",
        choices=["all", "ro", "rw"],
        default=None,
        help="Initializes the specified EEPROM partition with interactive input",
    )

    parser.add_argument(
        "-f",
        "--file",
        type=str,
        help="""
            Specify the file path to read from or write to. For use with the -r or -w
            flags
        """,
    )

    args = parser.parse_args()
    read = args.read
    write = args.write
    initalize = args.initialize
    file = args.file

    is_read = 0 if read is None else 1

    if not 0 < sum([0 if x is None else 1 for x in [read, write, initalize]]) < 2:
        print("Must choose exactly one of -r, -w, -i")
        exit(1)

    blu_eeprom = BLU_EEPROM()

    if read:
        print(f"Reading partition {read}")
        blu_eeprom.read()
        print(blu_eeprom)

        if file is not None:
            print(f"Saving to file {file}")
            with open(file, "wb") as f:
                if read in ["all", "ro"]:
                    f.write(blu_eeprom.ro_data.to_bytes())
                if read in ["all", "rw"]:
                    f.write(blu_eeprom.rw_data_0.to_bytes())
                    f.write(blu_eeprom.rw_data_1.to_bytes())
            print("Saved to file")

    if write:
        print(f"Writing parititon {write}")
        write_size = 0
        if write in ["all", "ro"]:
            write_size += blu_eeprom.ro_data.get_size()
        if write in ["all", "rw"]:
            write_size += blu_eeprom.rw_data_0.get_size()
            write_size += blu_eeprom.rw_data_1.get_size()
        if file is None:
            if (
                input(
                    f"No file specified, overwrite {write} partition with 0x00? (y/n):"
                )
                != "y"
            ):
                print("Aborted, did not overwrite partition")
                exit(0)
            bytes_to_write = b"\x00" * write_size
        else:
            print(f"Writing contents of file {file} to EEPROM")
            with open(file, "rb") as f:
                bytes_to_write = f.read()
            if len(bytes_to_write) != write_size:
                raise Exception(
                    f"File has wrong size: expected {write_size} "
                    f"but found {len(bytes_to_write)}"
                )

        if write in ["all", "ro"]:
            blu_eeprom.eeprom.write_mem_address(0, bytes_to_write)
        elif write == "rw":
            offset = blu_eeprom.ro_data.get_size()
            blu_eeprom.eeprom.write_mem_address(offset, bytes_to_write)

        print(f"Wrote to {len(bytes_to_write)} bytes to EEPROM")

    if initalize in ["all", "ro"]:
        print("Initializing RO partition")
        blu_eeprom.ro_data.serial_number = bytes(
            input("Enter Serial Number (string):"), "ASCII"
        )
        date_input = input(
            "Enter Date of Manufacture (integer or 'now' for current time):"
        )
        if date_input == "now":
            blu_eeprom.ro_data.date_of_manufacture_epoch_s = int(time.time())
        else:
            blu_eeprom.ro_data.date_of_manufacture_epoch_s = int(date_input)
        blu_eeprom.ro_data.mean_irradiance = float(
            input("Enter mean irradiance (float):")
        )
        blu_eeprom.ro_data.wavelength = float(input("Enter wavelength (float):"))
        blu_eeprom.ro_data.panel_layout_revision = int(
            input("Enter panel layout revision (int, CLERK_P1=5, CLERK_P2=6):")
        )
        blu_eeprom.ro_data.burned_in = (
            input("Has module completed burn-in? y/n:").lower().startswith("y")
        )
        blu_eeprom.ro_data.irradiance_calibrated_by_gantry = (
            input("Was this module's irradiance calibrated with the gantry jig? y/n").lower().startswith("y")
        )
        blu_eeprom.ro_data.set_checksum()
        print(f"Set checksum to {blu_eeprom.ro_data.crc}")
        blu_eeprom.write_ro()
        print("Wrote to RO partition")

    if initalize in ["all", "rw"]:
        print("Initializing RW_0 partition")
        led_fluence = float(input("Enter LEDFluence in mJpcm2:"))
        led_fluence_list = [led_fluence] * LED_FLUENCE_CNT
        blu_eeprom.rw_data_0.LEDFluence_mJpcm2 = led_fluence_list
        blu_eeprom.rw_data_0.set_checksum()
        print(f"Set checksum to {blu_eeprom.rw_data_0.crc}")
        blu_eeprom.rw_data_1.from_bytes(blu_eeprom.rw_data_0.to_bytes())
        blu_eeprom.write_rw_0()
        print("Wrote to RW_0 partition")
        blu_eeprom.write_rw_1()
        print("Wrote to RW_1 partition")