import RPi.GPIO as GPIO
import time
BUTTON_OUT = 17   # driven pin
BUTTON_IN  = 10   # sensed pin
LONG_PRESS_SEC = 3.0

def button_watcher():
    GPIO.setmode(GPIO.BCM)
    GPIO.setup(BUTTON_OUT, GPIO.OUT)
    GPIO.setup(BUTTON_IN, GPIO.IN, pull_up_down=GPIO.PUD_DOWN)
    GPIO.output(BUTTON_OUT, GPIO.HIGH)   # idle high; button pulls IN high when pressed

    press_start = None
    while True:
        if GPIO.input(BUTTON_IN) == GPIO.HIGH:   # button closed
            if press_start is None:
                press_start = time.time()
            elif time.time() - press_start >= LONG_PRESS_SEC:
                print("Long press — factory reset")
                time.sleep(2)
                press_start = None
        else:
            press_start = None
        time.sleep(0.05)

button_watcher()
