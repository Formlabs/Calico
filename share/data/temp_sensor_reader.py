#!/usr/bin/env python3
"""
Simple TMP1075 temperature sensor reader for multiple I2C sensors.
Configure sensor addresses in SENSOR_ADDRESSES list.
"""
import argparse
import time
from typing import List, Dict
from smbus2 import SMBus

# TMP1075 Configuration
I2C_BUS = "/dev/i2c-1"
TEMP_REGISTER = 0x00  # Temperature result register
CONFIG_REGISTER = 0x01  # Configuration register

# Configure your sensor addresses here (common TMP1075 addresses)
SENSOR_ADDRESSES = [0x48, 0x49, 0x4A, 0x4B]


class TMP1075:
    """Simple TMP1075 temperature sensor driver."""
    
    def __init__(self, address: int, bus: SMBus):
        self.address = address
        self.bus = bus
    
    def read_temperature(self) -> float:
        """Read temperature in Celsius."""
        # Read 2 bytes from temperature register
        data = self.bus.read_i2c_block_data(self.address, TEMP_REGISTER, 2)
        
        # Convert to temperature (12-bit resolution, 0.0625°C per LSB)
        temp_raw = (data[0] << 4) | (data[1] >> 4)
        
        # Handle negative temperatures (two's complement)
        if temp_raw & 0x800:
            temp_raw -= 0x1000
        
        return temp_raw * 0.0625


class TempSensorReader:
    """Manager for multiple TMP1075 sensors."""
    
    def __init__(self, addresses: List[int] = SENSOR_ADDRESSES):
        self.bus = SMBus(I2C_BUS)
        self.sensors: Dict[int, TMP1075] = {}
        
        # Discover available sensors
        for addr in addresses:
            try:
                sensor = TMP1075(addr, self.bus)
                sensor.read_temperature()  # Test read
                self.sensors[addr] = sensor
                print(f"✓ Sensor found at address 0x{addr:02X}")
            except OSError:
                print(f"✗ No sensor at address 0x{addr:02X}")
        
        if not self.sensors:
            raise OSError("No TMP1075 sensors found on I2C bus")
    
    def read_all(self) -> Dict[int, float]:
        """Read temperatures from all sensors."""
        return {addr: sensor.read_temperature() 
                for addr, sensor in self.sensors.items()}
    
    def print_temperatures(self, temps: Dict[int, float]) -> None:
        """Pretty print temperature readings."""
        for addr, temp in temps.items():
            print(f"Sensor 0x{addr:02X}: {temp:6.2f}°C")


def monitor_mode(reader: TempSensorReader, interval: float) -> None:
    """Continuously monitor temperatures."""
    print(f"\nMonitoring temperatures every {interval}s (Ctrl+C to stop)...\n")
    try:
        while True:
            temps = reader.read_all()
            timestamp = time.strftime("%Y-%m-%d %H:%M:%S")
            print(f"[{timestamp}]")
            reader.print_temperatures(temps)
            print()
            time.sleep(interval)
    except KeyboardInterrupt:
        print("\nMonitoring stopped")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Read TMP1075 temperature sensors on I2C bus"
    )
    
    parser.add_argument(
        "-m", "--monitor",
        action="store_true",
        help="Continuously monitor temperatures"
    )
    
    parser.add_argument(
        "-i", "--interval",
        type=float,
        default=1.0,
        help="Monitoring interval in seconds (default: 1.0)"
    )
    
    parser.add_argument(
        "-a", "--addresses",
        type=lambda x: [int(a, 0) for a in x.split(",")],
        default=SENSOR_ADDRESSES,
        help="Comma-separated sensor addresses (hex or decimal, e.g., '0x48,0x49')"
    )
    
    args = parser.parse_args()
    
    # Initialize reader
    reader = TempSensorReader(args.addresses)
    print(f"Found {len(reader.sensors)} sensor(s)\n")
    
    # Read or monitor
    if args.monitor:
        monitor_mode(reader, args.interval)
    else:
        temps = reader.read_all()
        reader.print_temperatures(temps)
