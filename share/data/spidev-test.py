#!/usr/bin/env python3
"""
Simple SPI peripheral test script using spidev library.
This script opens an SPI connection and performs basic read/write operations.
"""

import spidev
import time

def test_spi():
    # Create SPI object
    spi = spidev.SpiDev()
    
    try:
        # Open SPI bus 0, device (CS) 0
        spi.open(0, 0)
        
        # Set SPI speed and mode
        spi.max_speed_hz = 10000000  # 10 MHz
        spi.mode = 0  # SPI mode 0 (CPOL=0, CPHA=0)
        spi.bits_per_word = 8
        
        print("SPI Configuration:")
        print(f"  Max Speed: {spi.max_speed_hz} Hz")
        print(f"  Mode: {spi.mode}")
        print(f"  Bits per word: {spi.bits_per_word}")
        print()
        
        # Test 1: Simple loopback test (requires MISO-MOSI connection)
        print("Test 1: Sending test data...")
        test_data = [0x01, 0x02, 0x03, 0x04, 0x05]
        print(f"  TX: {[hex(x) for x in test_data]}")
        
        # Transfer data (send and receive simultaneously)
        response = spi.xfer2(test_data)
        print(f"  RX: {[hex(x) for x in response]}")
        print()
        
        # Test 2: Read a register (example)
        print("Test 2: Reading single byte...")
        read_data = spi.readbytes(1)
        print(f"  RX: {hex(read_data[0])}")
        print()
        
        # Test 3: Write and read
        print("Test 3: Write and read sequence...")
        write_data = [0xAA, 0x55, 0xFF, 0x00]
        print(f"  Writing: {[hex(x) for x in write_data]}")
        spi.writebytes(write_data)
        
        time.sleep(0.1)  # Small delay
        
        read_data = spi.readbytes(4)
        print(f"  Reading: {[hex(x) for x in read_data]}")
        print()
        
        print("SPI test completed successfully!")
        
    except Exception as e:
        print(f"Error during SPI test: {e}")
        print("\nNote: Make sure:")
        print("  1. SPI is enabled on your system")
        print("  2. You have proper permissions (may need sudo)")
        print("  3. spidev library is installed: pip install spidev")
        print("  4. An SPI device is connected (or MISO/MOSI looped for testing)")
        
    finally:
        # Close SPI connection
        spi.close()
        print("\nSPI connection closed.")

if __name__ == "__main__":
    print("=== SPI Peripheral Test ===\n")
    test_spi()
