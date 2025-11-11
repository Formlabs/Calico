#!/usr/bin/env python3
"""
Simple KXTJ3 accelerometer reader for I2C bus.
Configure sensor address in SENSOR_ADDRESS constant.
"""
import argparse
import time
import struct
from typing import Tuple
from smbus2 import SMBus

# I2C Configuration
DEFAULT_I2C_BUS = 2
SENSOR_ADDRESS = 0x0E  # Default KXTJ3 address (can be 0x0E or 0x0F)

# KXTJ3 Registers
REG_WHO_AM_I = 0x0F      # Device identification (should return 0x35)
REG_CTRL_REG1 = 0x1B     # Control register 1
REG_DATA_CTRL = 0x21     # Data control register
REG_XOUT_L = 0x06        # X-axis LSB
REG_STATUS = 0x18        # Status register

# Configuration values
WHO_AM_I_VALUE = 0x35    # Expected device ID
CTRL_REG1_PC1 = 0x80     # Operating mode (PC1=1)
CTRL_REG1_RES = 0x40     # Resolution mode (12-bit)

# G-range settings (bits 3-4 in CTRL_REG1)
GSEL_2G = 0x00   # ±2g range
GSEL_4G = 0x08   # ±4g range
GSEL_8G = 0x10   # ±8g range (default)
GSEL_16G = 0x18  # ±16g range (14-bit mode only)

RANGE_MAP = {
    2: (GSEL_2G, 2.0),
    4: (GSEL_4G, 4.0),
    8: (GSEL_8G, 8.0),
    16: (GSEL_16G, 16.0),
}


class KXTJ3:
    """Simple KXTJ3 accelerometer driver."""
    
    def __init__(self, address: int, bus: SMBus, g_range: int = 8):
        self.address = address
        self.bus = bus
        
        # Validate and set range
        if g_range not in RANGE_MAP:
            raise ValueError(f"Invalid g_range: {g_range}. Must be one of {list(RANGE_MAP.keys())}")
        
        self.gsel_bits, self.range = RANGE_MAP[g_range]
        
        # Verify device
        device_id = self.bus.read_byte_data(self.address, REG_WHO_AM_I)
        if device_id != WHO_AM_I_VALUE:
            raise ValueError(f"Invalid device ID: 0x{device_id:02X}, expected 0x{WHO_AM_I_VALUE:02X}")
        
        # Initialize sensor
        self._initialize()
    
    def _initialize(self) -> None:
        """Initialize sensor with default settings."""
        # Set to standby mode first
        self.bus.write_byte_data(self.address, REG_CTRL_REG1, 0x00)
        time.sleep(0.01)
        
        # Configure: 12-bit resolution, selected g-range, operating mode
        ctrl_reg1 = CTRL_REG1_PC1 | CTRL_REG1_RES | self.gsel_bits
        self.bus.write_byte_data(self.address, REG_CTRL_REG1, ctrl_reg1)
        
        # Set output data rate to 12.5Hz
        self.bus.write_byte_data(self.address, REG_DATA_CTRL, 0x00)
        
        time.sleep(0.02)  # Allow sensor to stabilize
    
    def read_acceleration(self) -> Tuple[float, float, float]:
        """Read acceleration in g's (x, y, z)."""
        # Read 6 bytes starting from XOUT_L
        data = self.bus.read_i2c_block_data(self.address, REG_XOUT_L, 6)
        
        # Convert to 12-bit signed values (left-justified in 16-bit)
        x_raw = struct.unpack('<h', bytes([data[0], data[1]]))[0] >> 4
        y_raw = struct.unpack('<h', bytes([data[2], data[3]]))[0] >> 4
        z_raw = struct.unpack('<h', bytes([data[4], data[5]]))[0] >> 4
        
        # Convert to g's (12-bit: -2048 to 2047)
        scale = self.range / 2048.0
        x = x_raw * scale
        y = y_raw * scale
        z = z_raw * scale
        
        return (x, y, z)
    
    def read_status(self) -> int:
        """Read status register."""
        return self.bus.read_byte_data(self.address, REG_STATUS)


class AccelReader:
    """Manager for KXTJ3 accelerometer."""
    
    def __init__(self, address: int = SENSOR_ADDRESS, bus_number: int = DEFAULT_I2C_BUS, g_range: int = 8):
        i2c_bus = f"/dev/i2c-{bus_number}"
        self.bus = SMBus(i2c_bus)
        
        try:
            self.sensor = KXTJ3(address, self.bus, g_range)
            print(f"KXTJ3 found at address 0x{address:02X} on {i2c_bus} (±{g_range}g)")
        except (OSError, ValueError) as e:
            raise OSError(f"Failed to initialize KXTJ3 at 0x{address:02X}: {e}")
    
    def read(self) -> Tuple[float, float, float]:
        """Read acceleration values."""
        return self.sensor.read_acceleration()
    
    def print_acceleration(self, x: float, y: float, z: float) -> None:
        """Pretty print acceleration readings."""
        magnitude = (x**2 + y**2 + z**2)**0.5
        print(f"X: {x:+7.3f}g  Y: {y:+7.3f}g  Z: {z:+7.3f}g  |A|: {magnitude:6.3f}g")


def monitor_mode(reader: AccelReader, interval: float) -> None:
    """Continuously monitor acceleration."""
    print(f"\nMonitoring acceleration every {interval}s (Ctrl+C to stop)...\n")
    try:
        while True:
            x, y, z = reader.read()
            timestamp = time.strftime("%Y-%m-%d %H:%M:%S")
            print(f"[{timestamp}]  ", end="")
            reader.print_acceleration(x, y, z)
            time.sleep(interval)
    except KeyboardInterrupt:
        print("\nMonitoring stopped")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Read KXTJ3 accelerometer on I2C bus"
    )
    
    parser.add_argument(
        "-m", "--monitor",
        action="store_true",
        help="Continuously monitor acceleration"
    )
    
    parser.add_argument(
        "-i", "--interval",
        type=float,
        default=0.2,
        help="Monitoring interval in seconds (default: 0.2)"
    )
    
    parser.add_argument(
        "-a", "--address",
        type=lambda x: int(x, 0),
        default=SENSOR_ADDRESS,
        help=f"Sensor address in hex (default: 0x{SENSOR_ADDRESS:02X})"
    )
    
    parser.add_argument(
        "-b", "--bus",
        type=int,
        default=DEFAULT_I2C_BUS,
        help=f"I2C bus number (default: {DEFAULT_I2C_BUS})"
    )
    
    parser.add_argument(
        "-g", "--range",
        type=int,
        choices=[2, 4, 8, 16],
        default=8,
        help="Accelerometer range in g (default: 8)"
    )
    
    args = parser.parse_args()
    
    # Initialize reader
    reader = AccelReader(args.address, args.bus, args.range)
    print()
    
    # Read or monitor
    if args.monitor:
        monitor_mode(reader, args.interval)
    else:
        x, y, z = reader.read()
        reader.print_acceleration(x, y, z)
