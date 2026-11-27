#!/usr/bin/python
import smbus
import time
import RPi.GPIO as GPIO
import sys
 
#bus = smbus.SMBus(0)  # Rev 1 Pi uses 0
bus = smbus.SMBus(1) # Rev 2 Pi uses 1
num_args = len(sys.argv)
each_time = 1
if(num_args>1):
    each_time = float(sys.argv[1])

 
 
RED_LED=21
lower_left=0x21
lower_right=0x27
# dot   comma  dot  comma
commas = 0x5
#commas = 0xA

devices = [lower_left, lower_right]

for device in devices:
    bus.write_byte_data(device,0x00,0x00)
    time.sleep(0.01)
    bus.write_byte_data(device,0x01,0x00)
    print(device, "\n")
    time.sleep(0.01)

bus.write_byte_data(lower_left,0x15,0xff)
time.sleep(0.01)
bus.write_byte_data(lower_left,0x14,0xff)
time.sleep(0.01)
bus.write_byte_data(lower_right,0x15,0xff)
time.sleep(0.01)
bus.write_byte_data(lower_right,0x14,0x0f)
time.sleep(0.01)

GPIO.setmode(GPIO.BCM)
GPIO.setup(RED_LED, GPIO.OUT)
GPIO.output(RED_LED, GPIO.HIGH)

print("Press CTRL-C to exit.")
try:
    while True:
        for i in range(0,10):
            number = 9-i
            print(number, "\n")
            combined = (number << 4) | number
            bus.write_byte_data(lower_left,0x15,combined)
            time.sleep(0.01)
            bus.write_byte_data(lower_right,0x15,combined)
            time.sleep(0.01)
            bus.write_byte_data(lower_left,0x14,combined)
            time.sleep(0.01)

            specialcombined = commas << 4 | number

            bus.write_byte_data(lower_right,0x14,specialcombined)
            time.sleep(each_time)
        pass
finally:
    bus.write_byte_data(lower_left,0x15,0xff)
    time.sleep(0.01)
    bus.write_byte_data(lower_left,0x14,0xff)
    time.sleep(0.01)
    bus.write_byte_data(lower_right,0x15,0xff)
    time.sleep(0.01)
    bus.write_byte_data(lower_right,0x14,0x0f)
    GPIO.output(RED_LED, GPIO.LOW)
    GPIO.cleanup()
