#!/usr/bin/env python3
import time
import argparse
import threading
from pprint import pformat
from struct import Struct
from dataclasses import dataclass, astuple, asdict

from smbus2 import SMBus
from diesel.hardware.drivers.eeprom.m24m01 import M24M01
from diesel.hardware.drivers.eeprom.m24c02 import M24C02
from formlabs.hardware.eeprom.data_format.fletcher32 import fletcher32


PROGRAM = "LCD EEPROM Utility"
DESCRIPTION = """Tool to interact with the LCD EEPROM
use one of the following flags: -r -w -i to read to, write from, or initialize the EEPROM.

Example: "-r all" to read all partitions
"-w all" to erase all paritions
"-i ro" to initialize read-only partition
"""


# LCD RO and RW formats are defined in
# https://docs.google.com/spreadsheets/d/116SZ6Yq1SlWWYlpM25AS5-JKMr6b2leBqccC3ysQ6Kw/
LCD_EEPROM_RO_STRUCT_V0: Struct = Struct("< B I 27s I f H 10s")
LCD_EEPROM_RO_STRUCT_V1: Struct = Struct("< B I 27s I f H f 6s")
LCD_EEPROM_RO_STRUCT_V2: Struct = Struct("< B I 27s I f H f H 4s")
LCD_EEPROM_RO_STRUCT_V3: Struct = Struct("< B I 27s I f H f ? 5s")
LCD_EEPROM_RO_HEADER_SIZE = 5


@dataclass
class LCD_EEPROM_RO_DATA:
    data_version: int = 3
    crc: int = 0
    serial_number: bytes = b""
    date_of_manufacture_epoch_s: int = 0
    transmission_fraction: float = 0.1
    contrast_ratio: int = 450
    ir_coefficient: float = 1.0
    burned_in: bool = False
    reserved: bytes = b""

    def from_bytes(self, input_bytes: bytes) -> None:
        version = input_bytes[0]
        if version == 0:
            fmt = LCD_EEPROM_RO_STRUCT_V0
            (
                self.data_version,
                self.crc,
                self.serial_number,
                self.date_of_manufacture_epoch_s,
                self.transmission_fraction,
                self.contrast_ratio,
                self.reserved,
            ) = fmt.unpack(input_bytes[: fmt.size])
        elif version == 1:
            fmt = LCD_EEPROM_RO_STRUCT_V1
            (
                self.data_version,
                self.crc,
                self.serial_number,
                self.date_of_manufacture_epoch_s,
                self.transmission_fraction,
                self.contrast_ratio,
                self.ir_coefficient,
                self.reserved,
            ) = fmt.unpack(input_bytes[: fmt.size])
        elif version == 2:
            fmt = LCD_EEPROM_RO_STRUCT_V2
            (
                self.data_version,
                self.crc,
                self.serial_number,
                self.date_of_manufacture_epoch_s,
                self.transmission_fraction,
                self.contrast_ratio,
                self.ir_coefficient,
                burn_in_duration_min,
                self.reserved,
            ) = fmt.unpack(input_bytes[: fmt.size])
            self.burned_in = burn_in_duration_min > 0
        else:
            fmt = LCD_EEPROM_RO_STRUCT_V3
            (
                self.data_version,
                self.crc,
                self.serial_number,
                self.date_of_manufacture_epoch_s,
                self.transmission_fraction,
                self.contrast_ratio,
                self.ir_coefficient,
                self.burned_in,
                self.reserved,
            ) = fmt.unpack(input_bytes[: fmt.size])

    def to_bytes(self) -> bytes:
        if self.data_version == 0:
            return LCD_EEPROM_RO_STRUCT_V0.pack(
                self.data_version,
                self.crc,
                self.serial_number,
                self.date_of_manufacture_epoch_s,
                self.transmission_fraction,
                self.contrast_ratio,
                self.reserved,
            )
        if self.data_version == 1:
            return LCD_EEPROM_RO_STRUCT_V1.pack(
                self.data_version,
                self.crc,
                self.serial_number,
                self.date_of_manufacture_epoch_s,
                self.transmission_fraction,
                self.contrast_ratio,
                self.ir_coefficient,
                self.reserved,
            )
        # Treat v2 and v3 the same. This means that v2 data isn't perfectly preserved,
        # but that version doesn't actually exist in the wild.
        return LCD_EEPROM_RO_STRUCT_V3.pack(
            self.data_version,
            self.crc,
            self.serial_number,
            self.date_of_manufacture_epoch_s,
            self.transmission_fraction,
            self.contrast_ratio,
            self.ir_coefficient,
            self.burned_in,
            self.reserved,
        )

    def get_size(self) -> int:
        if self.data_version == 0:
            return LCD_EEPROM_RO_STRUCT_V0.size
        if self.data_version == 1:
            return LCD_EEPROM_RO_STRUCT_V1.size
        if self.data_version == 2:
            return LCD_EEPROM_RO_STRUCT_V2.size
        return LCD_EEPROM_RO_STRUCT_V3.size

    def is_checksum_valid(self) -> bool:
        body = self.to_bytes()[LCD_EEPROM_RO_HEADER_SIZE:]
        return fletcher32(body) == self.crc

    def set_checksum(self) -> None:
        body = self.to_bytes()[LCD_EEPROM_RO_HEADER_SIZE:]
        self.crc = fletcher32(body)

    def __str__(self) -> str:
        return pformat(asdict(self), sort_dicts=False)


LCD_EEPROM_RW_STRUCT_v0x: Struct = Struct("< B I I I 3s")
LCD_EEPROM_RW_STRUCT_v1x: Struct = Struct("< B I I I I H 13s")
LCD_EEPROM_RW_HEADER_SIZE = 5


@dataclass
class LCD_EEPROM_RW_DATA:

    data_version: int = 0x11
    crc: int = 0
    average_lifetime_energy_mJpcm2: int = 0
    number_of_layers: int = 0
    transmission_scaled_incident_energy_mJpcm2: int = 0
    z_force_debris_detect_count: int = 0
    reserved: bytes = b""

    def from_bytes(self, input_bytes: bytes) -> None:
        version = input_bytes[0]
        if version in (0x00, 0x01):
            format_struct = LCD_EEPROM_RW_STRUCT_v0x
            (
                self.data_version,
                self.crc,
                self.average_lifetime_energy_mJpcm2,
                self.number_of_layers,
                self.reserved,
            ) = format_struct.unpack(input_bytes[: format_struct.size])
        else:
            # version 1.x
            format_struct = LCD_EEPROM_RW_STRUCT_v1x
            (
                self.data_version,
                self.crc,
                self.average_lifetime_energy_mJpcm2,
                self.number_of_layers,
                self.transmission_scaled_incident_energy_mJpcm2,
                self.z_force_debris_detect_count,
                self.reserved,
            ) = format_struct.unpack(input_bytes[: format_struct.size])

    def to_bytes(self) -> bytes:
        if self.data_version in (0x00, 0x01):
            return LCD_EEPROM_RW_STRUCT_v0x.pack(
                self.data_version,
                self.crc,
                self.average_lifetime_energy_mJpcm2,
                self.number_of_layers,
                self.reserved,
            )
        # version 1.x
        return LCD_EEPROM_RW_STRUCT_v1x.pack(*astuple(self))

    def get_size(self) -> int:
        if self.data_version in (0x00, 0x01):
            return LCD_EEPROM_RW_STRUCT_v0x.size
        return LCD_EEPROM_RW_STRUCT_v1x.size

    def is_checksum_valid(self) -> bool:
        body = self.to_bytes()[LCD_EEPROM_RW_HEADER_SIZE:]
        return fletcher32(body) == self.crc

    def set_checksum(self) -> None:
        body = self.to_bytes()[LCD_EEPROM_RW_HEADER_SIZE:]
        self.crc = fletcher32(body)

    def __str__(self) -> str:
        return pformat(asdict(self), sort_dicts=False)


class LCD_EEPROM:
    def __init__(self) -> None:
        self.eeprom_lock = threading.Lock()
        self.eeprom_bus = SMBus("/dev/i2c-2")
        self.eeprom_address = 0x50
        self.eeprom = M24C02(self.eeprom_address, self.eeprom_bus, self.eeprom_lock)
        self.eeprom.read_mem_address(0x00, 1)

        self.ro_data = LCD_EEPROM_RO_DATA()
        self.rw_data_0 = LCD_EEPROM_RW_DATA()
        self.rw_data_1 = LCD_EEPROM_RW_DATA()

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
            raise Exception("LCD EEPROM not found") from e

        except UnicodeDecodeError:
            print("BLU EEPROM not programmed")
            raise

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

    parser = argparse.ArgumentParser(prog=PROGRAM, description=DESCRIPTION)

    parser.add_argument(
        "-r",
        "--read",
        choices=["all", "ro", "rw"],
        default=None,
        help="""
            Reads the specified EEPROM partiton and prints out interpreted data,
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
        help="Initializes the specified EEPROM partiton with interactive input",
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

    lcd_eeprom = LCD_EEPROM()

    if read:
        print(f"Reading partition {read}")
        lcd_eeprom.read()
        print(lcd_eeprom)

        if file is not None:
            print(f"Saving to file {file}")
            with open(file, "wb") as f:
                if read in ["all", "ro"]:
                    f.write(lcd_eeprom.ro_data.to_bytes())
                if read in ["all", "rw"]:
                    f.write(lcd_eeprom.rw_data_0.to_bytes())
                    f.write(lcd_eeprom.rw_data_1.to_bytes())
            print("Saved to file")

    if write:
        print(f"Writing parititon {write}")
        write_size = 0
        if write in ["all", "ro"]:
            write_size += lcd_eeprom.ro_data.get_size()
        if write in ["all", "rw"]:
            write_size += lcd_eeprom.rw_data_0.get_size()
            write_size += lcd_eeprom.rw_data_1.get_size()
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
            lcd_eeprom.eeprom.write_mem_address(0, bytes_to_write)
        elif write == "rw":
            offset = lcd_eeprom.ro_data.get_size()
            lcd_eeprom.eeprom.write_mem_address(offset, bytes_to_write)

        print(f"Wrote to {len(bytes_to_write)} bytes to EEPROM")

    if initalize in ["all", "ro"]:
        print("Initializing RO partition")
        lcd_eeprom.ro_data.serial_number = bytes(
            input("Enter Serial Number (string):"), "ASCII"
        )
        date_input = input(
            "Enter Date of Manufacture (integer or 'now' for current time):"
        )
        if date_input == "now":
            lcd_eeprom.ro_data.date_of_manufacture_epoch_s = int(time.time())
        else:
            lcd_eeprom.ro_data.date_of_manufacture_epoch_s = int(date_input)
        lcd_eeprom.ro_data.transmission_fraction = float(
            input("Enter transmission between 0 and 1 (float):")
        )
        lcd_eeprom.ro_data.contrast_ratio = int(
            input("Enter contrast ratio as N:1 (int):")
        )
        lcd_eeprom.ro_data.ir_coefficient = float(
            input("Enter IR coefficient (float):")
        )
        lcd_eeprom.ro_data.burned_in = (
            input("Has module completed burn-in? y/n:").lower().startswith("y")
        )
        lcd_eeprom.ro_data.set_checksum()
        print(f"Set checksum to {lcd_eeprom.ro_data.crc}")
        lcd_eeprom.write_ro()
        print("Wrote to RO partition")

    if initalize in ["all", "rw"]:
        print("Initializing RW partition")
        lcd_eeprom.rw_data_0.average_lifetime_energy_mJpcm2 = int(
            input("Enter average lifetime energy in mJ/cm2 (int):")
        )
        lcd_eeprom.rw_data_0.number_of_layers = int(
            input("Enter number of layers printed (int):")
        )
        lcd_eeprom.rw_data_0.transmission_scaled_incident_energy_mJpcm2 = int(
            input("Enter transmission-scaled incident energy in mJ/cm2 (int):")
        )
        lcd_eeprom.rw_data_0.z_force_debris_detect_count = int(
            input("Enter Z force debris detect count (int):")
        )
        lcd_eeprom.rw_data_0.set_checksum()
        print(f"Set checksum to {lcd_eeprom.rw_data_0.crc}")
        lcd_eeprom.rw_data_1.from_bytes(lcd_eeprom.rw_data_0.to_bytes())
        lcd_eeprom.write_rw_0()
        print("Wrote to RW_0 partition")
        lcd_eeprom.write_rw_1()
        print("Wrote to RW_1 partition")
