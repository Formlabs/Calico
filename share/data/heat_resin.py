# python leash script to start the heater to 100 duty cycle and move the z axis up and down repeatedly
import time
from formlabs.task_engine.client import Leash

leash = Leash()


down_position_mm = 0.0  # Define the down position in mm
up_position_mm = 10.0   # Define the up position in mm
speed_mmps = 5.0      # Define the speed in mm/s

print("Setting heater to 100%")
leash.HeaterSetDutyCycle(100)
try:
    while True:
        leash.MCUAbsoluteMove('z', down_position_mm, speed_mmps)
        leash.MCUAbsoluteMove('z', up_position_mm, speed_mmps)
except KeyboardInterrupt as e:
    print("Movement interrupted by user.")
finally:
    leash.RunSettingsFile("Homing.json")
    leash.HeaterSetDutyCycle(0)
print("Done.")
