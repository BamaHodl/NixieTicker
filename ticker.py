#!/usr/bin/python3
LIVE=True
DEBUG=False
if LIVE:
    import RPi.GPIO as GPIO
import threading
import websocket
import json
if LIVE:
    import smbus2
import time
import datetime
import requests
import signal
import sys
import os
import math
import schedule
from collections import defaultdict
from pathlib import Path
import pprint
import subprocess


import argparse
parser = argparse.ArgumentParser()
parser.add_argument("--ip", help="display the ip of this machine on nixie tubes at startup",
                    type=str)
args = parser.parse_args()

def log(logstr):
    timestr = datetime.datetime.now().strftime("%Y%m%d %H:%M:%S")
    print(timestr, logstr)
    sys.stdout.flush()

class FormatPrinter(pprint.PrettyPrinter):
    def __init__(self, formats):
        super(FormatPrinter, self).__init__()
        self.formats = formats

    def format(self, obj, ctx, maxlvl, lvl):
        if type(obj) in self.formats:
            # Apply the custom format string to the object
            return self.formats[type(obj)] % obj, 1, 0
        return pprint.PrettyPrinter.format(self, obj, ctx, maxlvl, lvl)


BASE_PATH="/home/nixie/"
CONFIG_PATH = Path(BASE_PATH+"config.txt")
config = {}
def load_config():
    global config
    config = {}
    if CONFIG_PATH.exists():
        for line in CONFIG_PATH.read_text().splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            config[k.strip()] = v.strip()
    return config



script_dir = Path(__file__).resolve().parent
sys.path.insert(0, script_dir)

from lower_tubes import lower_tubes
from upper_tubes import upper_tubes

all_tubes = {
    'upper' : upper_tubes,
    'lower' : lower_tubes
}

from pin_maps import pin_maps, nixiePower_pin, function_buttons, other_pins

exiting=False
def exit_signaled(signum, frame):
    log(f"Got sig {signum}, attempting clean exit")
    global exiting
    exiting=True

signal.signal(signal.SIGINT, exit_signaled)
signal.signal(signal.SIGTERM, exit_signaled)


lock = threading.Lock()

if LIVE:
    bus = smbus2.SMBus(1) # Rev 2 Pi uses 1

cathode_protect_minutes=1
cathode_protect_duration_seconds=0.1

address_left=0x14
address_right=0x15

SATS_PER_BTC=100000000
BITS_PER_BTC=1000000

TRILLION=1000000000000
BILLION =1000000000
MILLION =1000000
THOUSAND=1000
TYPICAL_CBREWARD_VSIZE=369

devices=[upper_tubes['left_device'], upper_tubes['right_device'], lower_tubes['left_device'], lower_tubes['right_device']]

switch_pinmaps = ['volume', 'tone', 'onoff']
if not function_buttons:
    switch_pinmaps.append('function')




def time_float():
    return float(time.time_ns())/1000000000.0


HAS_UPPER=upper_tubes is not None and upper_tubes['digits'] > 0


#set up prior values
start_time_ms = time_float()
for tubeSet in [lower_tubes, upper_tubes]:
    tubeSet['previousValues'] = []
    for tube in tubeSet['configs']:
        previousValue = 0xF if tube['isNumber'] else 0
        priorValue = dict()
        priorValue['value'] = previousValue
        priorValue['time'] = start_time_ms
        tubeSet['previousValues'].append(priorValue)
    tubeSet['digit_usage'] = []
    for outputIndex in range(0, tubeSet['digits']):
        digit_length = []
        for digit in range(0, 10):
            digit_length.append(0.0)
        tubeSet['digit_usage'].append(digit_length)


def setup_volume_pins():
    if not LIVE:
        return
    if 'volume_output' in other_pins and other_pins['volume_output'] is not None:
        selected_volume = 'volume0'
        if selected_volume in other_pins['volume_output']:
            selected_pins = other_pins['volume_output'][selected_volume]
            for pin in selected_pins['off']:
                GPIO.setup(pin, GPIO.OUT)
                GPIO.output(pin, GPIO.LOW)
            for pin in selected_pins['on']:
                GPIO.setup(pin, GPIO.OUT)
                GPIO.output(pin, GPIO.LOW)
 

def reset_volume_pins():
    if not LIVE:
        return
    if 'volume_output' in other_pins and other_pins['volume_output'] is not None:
        selected_volume = 'volume0'
        if selected_volume in other_pins['volume_output']:
            selected_pins = other_pins['volume_output'][selected_volume]
            for pin in selected_pins['off']:
                GPIO.output(pin, GPIO.LOW)
            for pin in selected_pins['on']:
                GPIO.output(pin, GPIO.LOW)
 
def output_volume_pins():
    if not LIVE:
        return
    if 'volume_output' in other_pins and other_pins['volume_output'] is not None:
        selected_volume = get_selected_volume()
        if selected_volume in other_pins['volume_output']:
            selected_pins = other_pins['volume_output'][selected_volume]
            for pin in selected_pins['off']:
                GPIO.output(pin, GPIO.LOW)
            for pin in selected_pins['on']:
                GPIO.output(pin, GPIO.HIGH)
        else:
            log(f"ERROR: bad volume selected: {selected_volume}")


def output_on_pins():
    if LIVE:
        GPIO.output(nixiePower_pin, GPIO.HIGH)
    output_volume_pins()

def set_used(tubes, number, usedIndicator):
    configs = tubes['configs']
    outputs = configs.copy()
    for i in range(0,tubes['digits']):
        if configs[i][usedIndicator]:
            outputs[i]['value'] = number
        else:
            outputs[i]['value'] = 0xF
    if tubes['volume_index'] is not None:
        outputs[tubes['volume_index']]['value'] = volume_bits()
    if tubes['dot_index'] is not None:
        outputs[tubes['dot_index']]['value'] = 0
    sendbus(outputs, tubes, refresh=False)

def reset_used(tubes, usedIndicator):
    configs = tubes['configs']
    for i in range(0, tubes['digits']):
        configs[i][usedIndicator] = 0
    
def cathode_loop(duration, usedIndicator):
    log("running cathode_loop")
    for toSubtract in range(0, 10):
        number = 9-toSubtract
        set_used(upper_tubes, number, usedIndicator)
        set_used(lower_tubes, number, usedIndicator)
        time.sleep(duration)

    reset_used(upper_tubes, usedIndicator)
    reset_used(lower_tubes, usedIndicator)
    
def nightly_protection():
    log("running nightly_protection")

    global displaying_data
    was_on = displaying_data['on'] and 'sleep' != displaying_data['function']
    if not was_on:
        initialNixieSetup()
        if LIVE:
            GPIO.output(nixiePower_pin, GPIO.HIGH);
    cathode_loop(300, 'usedToday')
    if not was_on:
        if LIVE:
            GPIO.output(nixiePower_pin, GPIO.LOW);
        initialNixieSetup()
    else:
        refreshAll()
    return

    update_digit_usage()
    protection_plan={}

    for tubeset_name in all_tubes:
        protection_plan[tubeset_name] = {}
        tubes = all_tubes[tubeset_name]
        configs = tubes['configs']
        for tube_index in range (0, len(configs)):
            if configs[tube_index]['isNumber']:
                sorted_usages = sorted(tubes['digit_usage'][tube_index], reverse=True)
                max_used=sorted_usages[0]
                min_protection = max_used/300.0
                digit_plan = []
                for digit_index in range(0,10):
                    needed_protection = min_protection - tubes['digit_usage'][tube_index][digit_index]
                    #if max_used>0 and needed_protection < 30:
                        #needed_protection = 30.0 # exercise each digit 30 seconds minimum so long as tube used at all
                    digit_plan.append(needed_protection)
                protection_plan[tubeset_name].append(digit_plan)

    
    log("Protection plan as follows:")
    FormatPrinter({float: "%.2f"}).pprint(protection_plan)
    

    iteration_time = 1
    remaining_protection=True
    while remaining_protection:
        remaining_protection = False
        for tubeset_name in all_tubes:
            tubes = all_tubes[tubeset_name]
            protection_plan = protection_plans[tubeset_name]
            outputs = tubes['configs'].copy()
            for tube_index in range(0, len(config)):
                if outputs[tube_index]['isNumber']:
                    for digit_index in range(0, 10):
                        if protection_plan[tube_index][digit_index] > 0:
                            outputs[tube_index]['value'] = digit_index
                            protection_plan[tube_index][digit_index] -= iteration_time
                            remaining_protection = True
                else:
                    outputs[tube_index]['value'] = 0x0
            sendbus(outputs, tubes, False)
        sleep(iteration_time)


    reset_digit_usage()
    if not displaying_data['on'] or displaying_data['function'] == 'sleep':
        initialNixieSetup()
    else:
        refreshAll()

    

def cathode_protection():
    log("running cathode_protection")
    if displaying_data['on'] and displaying_data['function'] != 'sleep':
        cathode_loop(cathode_protect_duration_seconds, 'usedSinceProtect')
        refreshAll()




start_time = datetime.datetime.today().replace(microsecond=0)
current_data = {
    "btc" : 0,
    "btc_updates" : 0,
    "eth" : 0,
    "blockheight": 0,
    "stock_price": 0,
    "satvb": 0,
    "pending": 0,
    "percent": 0,
    "tone": "precision0",
    "volume": "volume0",
    "on": False,
    "function": 'function1',
    "autooff_triggered": False
}
displaying_data = current_data.copy()



DEBOUNCE_TIME_MS = 1 #milliseconds 

# Set the initial state and pull-up resistor for the switch

volume_changed=0
tone_changed=0
onoff_changed=0
function_changed=0


def get_current_data():
    with lock:
        return current_data.copy()

def get_selected_tone():
    return displaying_data['tone']

def get_selected_volume():
    return displaying_data['volume']


def update_digit_usage():
    now_float = time_float()
    for tubes in [upper_tubes, lower_tubes]:
        outputs = tubes['configs']
        for i in range (0, len(outputs)):
            if outputs[i]['isNumber'] and tubes['previousValues'][i]['value'] != 0xF:
                time_used = now_float - tubes['previousValues'][i]['time']
                tubes['digit_usage'][i][previousValue] += time_used
                tubes['previousValues'][i]['time'] = now_float


def reset_digit_usage():
    for tubes in [upper_tubes, lower_tubes]:
        outputs = tubes['configs']
        for digit_index in range (0, len(outputs)):
            if outputs[i]['isNumber']:
                for number in range(0,10):
                    tubes['digit_usage'][digit_index][number] = 0


def sendbus(outputs, tubes, refresh):

    # arrange them by device and address
    changed=False
    now_float = time_float()
    for i in range(0, len(outputs)):
        previousValue = tubes['previousValues'][i]['value']
        if outputs[i]['value'] != previousValue:
            if outputs[i]['isNumber'] and tubes['previousValues'][i]['value'] != 0xF:
                time_used = now_float - tubes['previousValues'][i]['time']
                tubes['digit_usage'][i][previousValue] += time_used
            tubes['previousValues'][i]['value'] = outputs[i]['value']
            tubes['previousValues'][i]['time'] = now_float
            changed=True

        if outputs[i]['value'] != 0xF:
            configs = tubes['configs']
            configs[i]['usedToday'] = True
            configs[i]['usedSinceProtect'] = True



    if not changed and not refresh:
        return False

    groups = defaultdict(list)
    for item in outputs:
        groups[(item['device'], item['address'])].append(item)

    for (device, address), items in groups.items():
        combinedOutput = 0
        for item in items:
            combinedOutput |= item['value'] << item['shift']
        if LIVE:
            try:
                bus.write_byte_data(device, address, combinedOutput)
                time.sleep(0.01)
            except OSError:
                log("OSError while attempting to write data to bus")
            except:
                log("Other error while attempting to write data to bus")
        else:
            print("Would call write_byte_data with ", hex(device), hex(address), hex(combinedOutput))

    if not LIVE:
        toPrint = "["
        for i in range(0, tubes['digits']):
            if outputs[i]['value'] == 0xF:
                toPrint += " "
            else:
                toPrint += chr(outputs[i]['value'] + ord('0'))
        toPrint += "]"
    
        print("Just printed ", toPrint, "to", "upper" if tubes == upper_tubes else "lower")

    return True
    

def volume_bits():
    selected_volume = get_selected_volume()
    if selected_volume == 'volume0':
        return 0
    elif selected_volume == 'volume1':
        return 0x2
    elif selected_volume == 'volume2':
        return 0x1
    elif selected_volume == 'volume3':
        return 0x3


def print_blank(tubes, refresh=False):
    outputs = tubes['configs'].copy()
    for tube in outputs:
        tube['value'] = 0xF if tube['isNumber'] else 0x0
    printed = sendbus(outputs, tubes, refresh)
    return printed


def print_number(tubes, toprint, desired_decimals, refresh=False):
    outputs = tubes['configs'].copy()
    dots_configs = tubes['dots']
    commas_configs = tubes['commas']
    dot_index = tubes['dot_index']
    volume_index = tubes['volume_index']
    abs_num = abs(toprint)
    int_digits = 1 if abs_num < 1 else math.floor(math.log10(abs_num)) + 1

    int_num = abs_num
    min_print = 0
    dot_bitmap = 0
    if dots_configs is not None:
        for dot_config in dots_configs:
            location = dot_config['location']
            if location <= desired_decimals and int_digits + location <= tubes['digits']:
                multiplier = 10**int(location)
                int_num = int(round(abs_num * multiplier))
                min_print = dot_config['location'] + 1
                dot_bitmap = 1 << dot_config['shift']
                break
    else:
        multiplier = 10**int(desired_decimals)
        min_print = desired_decimals+1
        int_num = int(round(abs_num * multiplier))

    if abs_num>0 and desired_decimals == 0 and commas_configs is not None and display_commas:
        for comma_config in commas_configs:
            if math.floor(math.log10(abs_num)) >= comma_config['location']:
                dot_bitmap |= 1 << comma_config['shift']

    printed_digits=0
    i=tubes['digits']
    while(int_num > 0 and i>0):
        value = int(int_num % 10)
        outputs[i-1]['value'] = value
        int_num = int(int_num/ 10)
        i -= 1
        printed_digits += 1
    while i>0:
        value = 0xf
        if desired_decimals>0 and i>tubes['digits']-min_print:
            value = 0
            printed_digits += 1
        outputs[i-1]['value'] = value
        i -= 1
    
    if volume_index is not None:
        outputs[volume_index]['value'] = volume_bits()

    if dot_index is not None:
        outputs[dot_index]['value'] = dot_bitmap

    printed = sendbus(outputs, tubes, refresh)
    return printed



def print_upper_btc(tubes, refresh=False):
    local_data = get_current_data()
    price = float(local_data['btc'])
    selected_tone = get_selected_tone()

    # if price is over 1000000 we can't print on upper without reducing precision
    if price!=0 and math.floor(math.log10(price)) >= tubes['digits'] and selected_tone=='precision0':
        selected_tone = 'precision1'

    if(selected_tone == 'precision0'):
        return print_number(tubes, price, 0, refresh)
    elif(selected_tone == 'precision1'):
        return print_number(tubes, price/1000.0, 2, refresh)
    elif(selected_tone == 'precision2'):
        return print_number(tubes, price/1000000.0, 4, refresh)
    elif(selected_tone == 'precision3'):
        if price>0:
            price = int(SATS_PER_BTC / price)
        else:
            price = 0
        return print_number(tubes, float(price), 0, refresh)


def print_lower_btc(tubes, refresh=False):
    local_data = get_current_data()
    price = float(local_data['btc'])
    if HAS_UPPER: #ignore precision if we have an upper
        return print_number(tubes, price, 0, refresh)
    selected_tone = get_selected_tone()
    if(selected_tone == 'precision0'):
        return print_number(tubes, price, 0, refresh)
    elif(selected_tone == 'precision1'):
        return print_number(tubes, float(price)/1000.0, 2, refresh)
    elif(selected_tone == 'precision2'):
        return print_number(tubes, float(price)/1000000.0, 4, refresh)
    elif(selected_tone == 'precision3'):
        price = int(SATS_PER_BTC / price)
        return print_number(tubes, float(price), 0, refresh)


def print_stock_price(tubes, refresh=False):
    local_data = get_current_data()
    price = local_data["stock_price"]
    if 0==price:
        return print_blank(tubes, refresh)
    return print_number(tubes, float(price), 2, refresh)


def print_lower_ethbtc(tubes, refresh=False):
    local_data = get_current_data()
    price = float(local_data['eth']) / float(local_data['btc']) if local_data['btc'] > 0 else 0.0
    if 0==price:
        return print_blank(tubes, refresh)

    if tubes['dots'] is None:
        return print_number(tubes, float(price), 5, refresh) # can do all 5 if using IN17's
    else:
        return print_number(tubes, float(price), 4, refresh) #if using IN12B we only have up to 4 decimal points

def print_current_date(tubes, refresh=False):
    now = datetime.datetime.now().replace(microsecond=0)
    return print_date(tubes, now, refresh)

def print_date(tubes, now, refresh=False):
    outputs = tubes['configs'].copy()
    now = now.replace(microsecond=0)
    dot_bitmap=0
        
    if tubes['dots'] is None and tubes['digits'] ==8: # special handling for IN18
        outputs[0]['value'] = int(now.month/10)
        outputs[1]['value'] = int(now.month%10)
        outputs[2]['value'] = 0xf
        outputs[3]['value'] = int(now.day/10)
        outputs[4]['value'] = int(now.day%10)
        outputs[5]['value'] = 0xf
        outputs[6]['value'] = int((now.year %100) / 10)
        outputs[7]['value'] = now.year%10
    else:
        startIndex = tubes['digits'] - 6
        for i in range (0, startIndex):
            outputs[i]['value'] = 0xf
        outputs[startIndex+0]['value'] = int(now.month/10)
        outputs[startIndex+1]['value'] = int(now.month%10)
        outputs[startIndex+2]['value'] = int(now.day/10)
        outputs[startIndex+3]['value'] = int(now.day%10)
        outputs[startIndex+4]['value'] = int((now.year%100) / 10)
        outputs[startIndex+5]['value'] = int((now.year%10))
        # prefer top dots for IN18 for date
        if tubes['upper_dots'] is not None:
            for dot_config in tubes['upper_dots']:
                if dot_config['location'] == 2 or dot_config['location'] == 4:
                    dot_bitmap |= 1 << dot_config['shift']
        else:
            if tubes['dots'] is not None:
                for dot_config in tubes['dots']:
                    if dot_config['location'] == 2 or dot_config['location'] == 4:
                        dot_bitmap |= 1 << dot_config['shift']

    if tubes['volume_index'] is not None:
        outputs[tubes['volume_index']]['value'] = volume_bits()

    if tubes['dot_index'] is not None:
        outputs[tubes['dot_index']]['value'] = dot_bitmap

    return sendbus(outputs, tubes, refresh)

def print_halving_percent(tubes, refresh=False):
    local_data = get_current_data()
    halving_number = int(local_data['blockheight'] / 210000)
    remaining_blocks = (halving_number+1)*210000 - local_data['blockheight']
    now = datetime.datetime.now()
    percent = (float(210000 - remaining_blocks) / 210000.0) * 100.0
    return print_number(tubes, percent, 2, refresh)


def print_halving_date(tubes, refresh=False):
    halving_number = int(local_data['blockheight'] / 210000)
    remaining_blocks = (halving_number+1)*210000 - local_data['blockheight']
    now = datetime.datetime.now()
    halving_date = now + datetime.timedelta(days=(remaining_blocks / 144))
    return print_date(tubes, halving_date, refresh)


def print_lower_time(tubes, refresh=False):
    if HAS_UPPER:
        return print_time(tubes, ignore_precision=True, refresh=refresh)
    else:
        return print_time(tubes, ignore_precision=False, refresh=refresh)

def print_time(tubes, ignore_precision=False, refresh=False):
    now = datetime.datetime.now()
    outputs = tubes['configs'].copy()
    selected_tone = get_selected_tone()

    dot_bitmap = 0

    if tubes['dots'] is None and tubes['digits'] ==8: # special handling for IN18
        outputs[0]['value'] = int(now.hour/10) 
        outputs[1]['value'] = int(now.hour%10)
        outputs[2]['value'] = 0xf
        outputs[3]['value'] = int(now.minute/10) 
        outputs[4]['value'] = int(now.minute%10)
        outputs[5]['value'] = 0xf
        outputs[6]['value'] = int((now.year %100) / 10)
        outputs[7]['value'] = now.year%10
    else:

        startIndex = tubes['digits'] - 6
        for i in range (0, startIndex):
            outputs[i]['value'] = 0xf

        if(ignore_precision or 'precision0' == selected_tone):
            outputs[startIndex+0]['value'] = int(now.hour/10)
            outputs[startIndex+1]['value'] = int(now.hour%10)
            outputs[startIndex+2]['value'] = int(now.minute/10)
            outputs[startIndex+3]['value'] = int(now.minute%10)
            outputs[startIndex+4]['value'] = int(now.second/10)
            outputs[startIndex+5]['value'] = int(now.second%10)
            outputs[startIndex+6]['value'] = 0xf
            if tubes['upper_dots'] is not None:
                for dot_config in tubes['upper_dots']:
                    if dot_config['location'] == 2 or dot_config['location'] == 4:
                        dot_bitmap |= 1 << dot_config['shift']
            if tubes['dots'] is not None:
                for dot_config in tubes['dots']:
                    if dot_config['location'] == 2 or dot_config['location'] == 4:
                        dot_bitmap |= 1 << dot_config['shift']
        else:
            outputs[startIndex+0]['value'] = 0xf
            outputs[startIndex+1]['value'] = 0xf
            outputs[startIndex+2]['value'] = int(now.hour/10)
            outputs[startIndex+3]['value'] = int(now.hour%10)
            outputs[startIndex+4]['value'] = int(now.minute/10)
            outputs[startIndex+5]['value'] = int(now.minute%10)
            if tubes['upper_dots'] is not None:
                for dot_config in tubes['upper_dots']:
                    if dot_config['location'] == 2:
                        dot_bitmap |= 1 << dot_config['shift']
            if tubes['dots'] is not None:
                for dot_config in tubes['dots']:
                    if dot_config['location'] == 2:
                        dot_bitmap |= 1 << dot_config['shift']

    if tubes['dot_index'] is not None:
       outputs[tubes['dot_index']]['value'] = dot_bitmap
    if tubes['volume_index'] is not None:
        outputs[tubes['volume_index']]['value'] = volume_bits()

    return sendbus(outputs, tubes, refresh)

def print_blockheight(tubes, refresh=False):
    local_data = get_current_data()
    blockheight = local_data['blockheight']
    if blockheight!=0 and math.floor(math.log10(blockheight)) >= tubes['digits']:
        return print_number(tubes, blockheight/1000.0, 2, refresh)
    return print_number(tubes, blockheight, 0, refresh)

def print_percent(tubes, refresh=False):
    return print_number(tubes, percent, 4, refresh)

def print_mempool(tubes, refresh=False):

    local_data = get_current_data()

    pending = local_data['pending']
    satvb = local_data['satvb']
    outputs = tubes['configs'].copy()
    selected_tone = get_selected_tone()
    upper_dots = tubes['upper_dots']
    dots = tubes['dots']
    if upper_dots is not None:
        max_left = tubes['digits'] - upper_dots[-1]['location']
        max_right = upper_dots[0]['location']
    else:
        max_left = tubes['digits']/2 - 1
        max_right = tubes['digits'] - max_left

    if "precision0" == selected_tone and (pending < 10**(tubes['digits'] - max_right) and satvb < 10**max_right):
        left_width = tubes['digits'] - max_right
        right_width = max_right
        dot_bitmap = 0
        if tubes['dot_index'] is not None:
            if upper_dots is not None:
                dot_bitmap |= upper_dots[0]['shift']
                dot_bitmap |= dots[0]['shift']
            outputs[tubes['dot_index']]['value'] = dot_bitmap
    elif "precision0" == selected_tone and (pending < 10**max_left and satvb < 10**(tubes['digits'] - max_left)):
        left_width = max_left
        right_width = tubes['digits'] - max_left
        dot_bitmap = 0
        if tubes['dot_index'] is not None:
            if upper_dots is not None:
                dot_bitmap |= upper_dots[-1]['shift']
                dot_bitmap |= dots[-1]['shift']
            outputs[tubes['dot_index']]['value'] = dot_bitmap
    else:
        left_width = 0
        right_width = tubes['digits']


    i = tubes['digits']

    def printPart(number, width):
        nonlocal i
        startI=i
        number = int(number)
        while(i>0 and i>startI-width):
            if number>0:
                outputs[i-1]['value'] = int(number%10)
                number = int(number/10)
            else:
                outputs[i-1]['value'] = 0xF
            i-=1
    
    printPart(satvb, right_width)
    printPart(pending, left_width)


    if tubes['volume_index'] is not None:
        outputs[tubes['volume_index']]['value'] = volume_bits()

    return sendbus(outputs, tubes, refresh)


def initialNixieSetup():
    if LIVE:
        GPIO.output(nixiePower_pin, GPIO.LOW);
        reset_volume_pins()
        initialized=False
        for i in range(0,20):
            try:
                if upper_tubes['configs'] is not None and len(upper_tubes['configs'])>0:
                    bus.write_byte_data(upper_tubes['left_device'],0x00,0x00)
                    bus.write_byte_data(upper_tubes['left_device'],0x01,0x00)
                    bus.write_byte_data(upper_tubes['right_device'],0x00,0x00)
                    bus.write_byte_data(upper_tubes['right_device'],0x01,0x00)
                if lower_tubes['configs'] is not None and len(lower_tubes['configs'])>0:
                    bus.write_byte_data(lower_tubes['left_device'],0x00,0x00)
                    bus.write_byte_data(lower_tubes['left_device'],0x01,0x00)
                    bus.write_byte_data(lower_tubes['right_device'],0x00,0x00)
                    bus.write_byte_data(lower_tubes['right_device'],0x01,0x00)
                initialized=True
                break
            except:
                log("Error during initial nixie setup, will retry...")
                time.sleep(5)
    if not initialized:
        raise Exception("Unable to initialize i2c devices...")
    for tubeSet in [upper_tubes, lower_tubes]:
        outputs = tubeSet['configs'].copy()
        for tube in outputs:
            tube['value'] = 0xF if tube['isNumber'] else 0x0
        sendbus(outputs, tubeSet, True)

# Set the GPIO to BCM
if LIVE:
    GPIO.setmode(GPIO.BCM)

def volume_callback(channel):
    log("volume_callback")
    global volume_changed
    volume_changed=1

def tone_callback(channel):
    log("tone_callback")
    global tone_changed
    tone_changed=1


def function_button_callback(channel):
    pinmap = pin_maps['function']
    global function_changed
    log("function_button_callback")
    state = GPIO.input(channel)
    if(GPIO.LOW==state):
        log(pinmap[channel] + " was pressed")
        global last_function_time
        last_function_time = datetime.datetime.now()
        new_function = pinmap[channel]
        with lock:
            if(current_data['function'] != new_function):
                current_data['function'] = new_function
                function_changed = 1
                return

def function_callback(channel):
    if function_buttons:
        function_button_callback(channel)
    else:
        log("function_callback selector")
        global function_changed
        function_changed=1


def onoff_callback(channel):
    global onoff_changed
    onoff_changed=1
    log("onoff_callback")


callbacks = {
    'volume'   : volume_callback,
    'tone'     : tone_callback,
    'function' : function_callback,
    'onoff'    : onoff_callback,
}

num_function_checks=0
def check_function_switch():
    global function_changed
    pinmap = pin_maps['function']
    pins = pinmap
    num_on=0
    which_on=[]
    for pin in pins:
        state = GPIO.input(pin)
        if GPIO.LOW == state:
            which_on.append(pin)

    needs_refresh=False

    if 1==len(which_on):
        function = pinmap[which_on[0]]
        if displaying_data['function'] != function:
            changed = True
            with lock:
                current_data['function'] = function
                needs_refresh=True
            log(function + " is now selected")
    global num_function_checks        
    num_function_checks+=1
    if needs_refresh:
        function_changed=0
        num_function_checks=0
        refreshAll()
        return True
    else:
        time.sleep(0.001)
        if num_function_checks>9:
            function_changed=0
            num_function_checks=0
            log("WARN: checked new function timed out with no change")
    
    return False



def check_new_function():

    if not function_buttons:
        return check_function_switch()

    global function_changed
    function_changed=0
    global displaying_data
    local_data = get_current_data()

    if(displaying_data['function'] != local_data['function']):
        if(displaying_data['function'] == 'sleep'):
            log("Waking from sleep to function: " + local_data['function'])
            output_on_pins()
        displaying_data['function'] = local_data['function']
        global last_function_time
        last_function_time = datetime.datetime.now()
        refreshAll()
        return True
    return False

num_onoff_checks=0
def check_new_onoff():
    pin = list(pin_maps['onoff'].keys())[0]
    time.sleep(0.01)
    if LIVE and not DEBUG:
        state=GPIO.input(pin)
        is_on = (state==GPIO.LOW)
    else:
        is_on = True
    needs_refresh=False
    global onoff_changed
    with lock:
        if(current_data['on'] != is_on):
            log("onoff check didn't match current, needs refresh")
            needs_refresh = True
            current_data['on'] = is_on
            get_initial_switch('function')
            # if it was sleeping before and turns on we need to change from sleep
            if function_buttons and is_on:
                current_data['function'] = 'function1'
                function_changed=1
            onoff_changed=0
    if onoff_changed and not needs_refresh:
        global num_onoff_checks
        num_onoff_checks+=1
        time.sleep(0.001)
        if(num_onoff_checks>9):
            onoff_changed=0
            num_onoff_checks=0
            log("WARN: checked new onoff timed out with no change")

    if needs_refresh:
        refreshAll()
        return True

    return False

num_volume_checks=0
def check_new_volume():
    global volume_changed
    pinmap = pin_maps['volume']
    pins = pinmap
    num_on=0
    which_on=[]
    for pin in pins:
        state = GPIO.input(pin)
        if GPIO.LOW == state:
            which_on.append(pin)

    needs_refresh=False

    if 1==len(which_on):
        volume = pinmap[which_on[0]]
        if displaying_data['volume'] != volume:
            changed = True
            with lock:
                current_data['volume'] = volume
                needs_refresh=True
            log(volume + " is now selected")
    global num_volume_checks        
    num_volume_checks+=1
    if needs_refresh:
        volume_changed=0
        num_volume_checks=0
        refreshAll()
        return True
    else:
        time.sleep(0.001)
        if num_volume_checks>9:
            volume_changed=0
            num_volume_checks=0
            log("WARN: checked new volume timed out with no change")
    
    return False


num_tone_checks=0
def check_new_tone():
    print("in check new tone")
    global tone_changed
    pinmap = pin_maps['tone']
    pins = pinmap
    num_on=0
    which_on=0
    for pin in pins:
        state = GPIO.input(pin)
        if GPIO.LOW == state:
            num_on+=1
            which_on = pin
    needs_refresh=False
    if 1==num_on:
        tone = pinmap[which_on]
        if displaying_data['tone'] != tone:
            with lock:
                current_data['tone'] = tone
                needs_refresh=True
            log(tone + " is now selected")
    global num_tone_checks
    num_tone_checks+=1
    if needs_refresh:
        tone_changed=0
        num_tone_checks=0
        refreshAll()
        return True
    else:
        time.sleep(0.001)
        if num_tone_checks>9:
            tone_changed=0
            num_tone_checks=0
            log("WARN: checked new tone timed out with no change")
    return False


def get_initial_switch(pinmap_name):
    for pin, pin_name in pin_maps[pinmap_name].items():
        state = GPIO.input(pin)
        if 0 == state:
            current_data[pinmap_name] = pin_name
            log(pin_name + " is now selected")
    

def setupPins():
    for key, pinmap in pin_maps.items():
        for pin in pinmap:
            GPIO.setup(pin, GPIO.IN, pull_up_down=GPIO.PUD_UP)

    GPIO.setup(nixiePower_pin, GPIO.OUT)
    GPIO.output(nixiePower_pin, GPIO.LOW);

    setup_volume_pins()

    # Initialize the switch state and previous state
    for switch_name in switch_pinmaps:
        get_initial_switch(switch_name)

    for pinmap_name, pin_map in pin_maps.items():
        for pin in pin_map:
            GPIO.add_event_detect(pin, GPIO.BOTH, callback=callbacks[pinmap_name], bouncetime=DEBOUNCE_TIME_MS)

if LIVE:
    setupPins()


btc_ticker="live_trades_btcusd"
btc_book="order_book_btcusd"
eth_ticker="live_trades_ethusd"

class Bitstamp(threading.Thread):
    def __init__(self):
        threading.Thread.__init__(self)


    def run(self):
        self.ws = websocket.WebSocketApp('wss://ws.bitstamp.net')
        self.ws.on_open = lambda ws: self.on_open(ws)
        self.ws.on_message = lambda ws, msg: self.on_message(ws, msg)
        self.ws.on_ping = lambda ws, msg: self.on_ping(ws, msg)
        self.ws.on_close = lambda ws, close_status_code, close_msg: self.on_close(ws, close_status_code, close_msg)
        self.ws.on_error = lambda ws, err: self.on_error(ws, err)

        while not exiting:
            try:
                log(f"starting run_forever in Bitstamp thread")
                self.ws.run_forever(ping_interval=10, ping_timeout=6)
            except:
                log(f"Exception in Bitstamp thread.  will retry")
                time.sleep(10)
        log("Bitstamp thread exiting run()")


    def on_error(self, ws, err):
        if exiting:
            return
        log(f"ERROR for Bitstamp thread: {err}.  Will reconnect in 10s...")
        self.ws.close()
        time.sleep(10)

        #while not exiting:
            #log(f"Reconnecting Bitstamp in on_error")
            #try:
                #log(f"starting run_forever in Bitstamp thread on_error")
                #self.ws.run_forever(ping_interval=10, ping_timeout=6)
            #except:
                #log(f"Exception in Bitstamp thread on_error.  will retry")
                #time.sleep(60)
        log("Bitstamp thread exiting on_error()")




    def on_close(self, ws, close_status_code, close_msg):
        log(f"Bitstamp got on_close code {close_status_code} msg {close_msg}")

    def book_update(self, book):
        best_bid=0
        best_ask=99999999999
        if 'bids' in book:
            bids = book['bids']
            if len(bids)>0:
                best_bid = int(float(bids[0][0]))
        if 'asks' in book:
            asks = book['asks']
            if len(asks)>0:
                best_ask = int(float(asks[0][0]))
        updated=False
        with lock:
            global current_data
            last_price = current_data['btc']
            if best_bid > last_price:
                current_data['btc'] = best_bid
                current_data['btc_updates']+=1
                updated = True
                last_price = best_bid
            elif best_ask < last_price:
                current_data['btc'] = best_ask
                current_data['btc_updates']+=1
                updated = True
                last_price = best_ask
        #if updated:
            #log("Updated from book to " + str(last_price)) 




    def on_message(self, ws, message):
        global current_data
        received = json.loads(message)
        if 'channel' in received and 'event' in received:
            if received['channel'] == btc_ticker and received['event']=='trade':
                price=received['data']['price']
                #log(received['channel'] + "received price of " + str(price))
                with lock:
                    current_data['btc'] = int(float(price))
                    current_data['btc_updates']+=1
            elif received['channel'] == eth_ticker and received['event']=='trade':
                price=received['data']['price']
                #log(received['channel'] + "received price of " + str(price))
                with lock:
                    current_data['eth'] = int(float(price))
            elif received['channel'] == btc_book:
                self.book_update(received['data'])


    def on_open(self, ws):
        btc_subscribe_message = {
            "event": "bts:subscribe",
            "data": {
                "channel" : btc_ticker
            }
        }
        book_subscribe_message = {
            "event": "bts:subscribe",
            "data": {
                "channel" : btc_book
            }
        }
        eth_subscribe_message = {
            "event": "bts:subscribe",
            "data": {
                "channel" : eth_ticker
            }
        }
        ws.send(json.dumps(btc_subscribe_message))
        ws.send(json.dumps(book_subscribe_message))
        ws.send(json.dumps(eth_subscribe_message))

    def on_ping(self, ws, message):
        ws.send(message, websocket.ABNF.OPCODE_PONG)

    def shutdown(self):
        self.ws.close()

class Finnhub(threading.Thread):
    def __init__(self, symbol, finnhub_key):
        threading.Thread.__init__(self)
        self.symbol = symbol
        self.ws = None
        self.finnhub_key = finnhub_key


    def run(self):
        if not self.finnhub_key:
            return
        self.ws = websocket.WebSocketApp(f"wss://ws.finnhub.io?token={self.finnhub_key}")
        self.ws.on_open = lambda ws: self.on_open(ws)
        self.ws.on_message = lambda ws, msg: self.on_message(ws, msg)
        self.ws.on_ping = lambda ws, msg: self.on_ping(ws, msg)
        self.ws.on_close = lambda ws, close_status_code, close_msg: self.on_close(ws, close_status_code, close_msg)
        self.ws.on_error = lambda ws, err: self.on_error(ws, err)


        try:
            url = "https://finnhub.io/api/v1/quote"

            params = {
                "symbol": self.symbol.upper(),
                "token": self.finnhub_key
            }

            response = requests.get(url, params=params, timeout=10)
            response.raise_for_status()

            quote = response.json()
            last_known_price = quote["c"]
            with lock:
                current_data["stock_price"] = float(last_known_price)
        except Exception as e:
            log("Unable to get last stock price, likely temporary internet issue")
        except:
            log("Other error while trying to get stock price")

        while not exiting:
            try:
                log(f"starting run_forever in Finnhub thread")
                self.ws.run_forever(ping_interval=10, ping_timeout=6)
            except:
                log(f"Exception in Finnhub thread.  will retry")
                time.sleep(10)
        log("Finnhub thread exiting run()")


    def on_error(self, ws, err):
        if exiting:
            return
        log(f"ERROR for Finnhub thread: {err}.  Will reconnect in 10s...")
        self.ws.close()
        time.sleep(10)

        log("Finnhub thread exiting on_error()")




    def on_close(self, ws, close_status_code, close_msg):
        log(f"Finnhub got on_close code {close_status_code} msg {close_msg}")


    def on_message(self, ws, message):
        global current_data
        received = json.loads(message)
        if "type" in received and received["type"] == "trade":
            price = 0
            for trade in received['data']:
                if trade["s"] == self.symbol:
                    price=trade["p"]
            with lock:
                current_data["stock_price"] = float(price)

    def on_open(self, ws):
        ws.send(json.dumps({"type": "subscribe", "symbol": self.symbol}))

    def on_ping(self, ws, message):
        ws.send(message, websocket.ABNF.OPCODE_PONG)

    def shutdown(self):
        if self.ws is not None:
            self.ws.close()


class Mempool(threading.Thread):
    def __init__(self):
        threading.Thread.__init__(self)

    def run(self):
        self.ws = websocket.WebSocketApp('wss://mempool.space/api/v1/ws')
        self.ws.on_open = lambda ws: self.on_open(ws)
        self.ws.on_message = lambda ws, msg: self.on_message(ws, msg)
        self.ws.on_ping = lambda ws, msg: self.on_ping(ws, msg)
        self.ws.on_close = lambda ws, close_status_code, close_msg: self.on_close(ws, close_status_code, close_msg)
        self.ws.on_error = lambda ws, err: self.on_error(ws, err)
        #self.ws.run_forever(ping_interval=10, ping_timeout=6, dispatcher=rel, reconnect=5)
        while not exiting:
            try:
                log(f"starting run_forever in Mempool thread")
                self.ws.run_forever(ping_interval=10, ping_timeout=6)
            except:
                log(f"Exception in Mempool thread.  will retry")
                time.sleep(10)
        log("Mempool thread exiting run()")



    def on_error(self, ws, err):
        if exiting:
            return
        log(f"ERROR for Mempool thread: {err}.  Will reconnect in 10s...")
        self.ws.close()
        time.sleep(10)

        #while not exiting:
            #log(f"Reconnecting Mempool in on_error")
            #try:
                #log(f"starting run_forever in Mempool thread on_error")
                #self.ws.run_forever(ping_interval=10, ping_timeout=6)
            #except:
                #log(f"Exception in Mempool thread on_error.  will retry")
                #time.sleep(60)
        log("Mempool thread exiting on_error()")



    def on_close(self, ws, close_status_code, close_msg):
        log(f"Mempool got on_close code {close_status_code} msg {close_msg}")

    def on_message(self, ws, message):
        global current_data
        data = json.loads(message)
        #log(json.dumps(data, indent=4))
        if 'blocks' in data:
            blockheight = data['blocks'][len(data['blocks'])-1]['height']
            with lock:
                current_data['blockheight'] = blockheight
            #log("got height " + str(blockheight))
        if 'mempool-blocks' in data:
            numblocks = len(data['mempool-blocks'])
            last_vsize = data['mempool-blocks'][numblocks-1]['blockVSize']
            # last one is typically a stack of mempool blocks in the gui and in json represented as a single super-sized block that needs to be divided
            if last_vsize > MILLION:
                numblocks=numblocks-1 + math.ceil(last_vsize/(MILLION-TYPICAL_CBREWARD_VSIZE))
            with lock:
                current_data['pending'] = numblocks
            #log("got mempool blocks " + str(numblocks))
        if 'fees' in data:
            satvb = data['fees']['fastestFee']
            with lock:
                current_data['satvb'] = satvb
            #log("got satvb " + str(satvb))

            #for block in blocks:
                #if(block['height'] > 

    def on_open(self, ws):
        subscribe_message = {
            "action": "want",
            "data": ["blocks", "mempool-blocks", "stats"],
        }
        ws.send(json.dumps(subscribe_message))



    def on_ping(self, ws, message):
        ws.send(message, websocket.ABNF.OPCODE_PONG)

    def shutdown(self):
        self.ws.close()

class Blockheight(threading.Thread):
    check_interval=datetime.timedelta(seconds=5)
    next_check_time = datetime.datetime.now() + check_interval
    api_url = "https://mempool.space/api/blocks/tip/height"

    def __init__(self):
        threading.Thread.__init__(self)
        self.closing = False

    def check_blockheight(self):
        response = requests.get(self.api_url)
        if 200 == response.status_code:
            blockheight = response.json()

            global current_data
            with lock:
                if current_data['blockheight'] != blockheight:
                    log(f"Got new blockheight {blockheight}")
                    current_data['blockheight'] = blockheight



    def run(self):
        return
        while not self.closing:
            if datetime.datetime.now() > self.next_check_time:
                try:
                    self.check_blockheight()
                except:
                    log("Exception when checking Blockheight")
                self.next_check_time = datetime.datetime.now() + self.check_interval
            else:
                time.sleep(0.5)

    def shutdown(self):
        self.closing = True

class Blockheight(threading.Thread):
    check_interval=datetime.timedelta(seconds=5)
    next_check_time = datetime.datetime.now() + check_interval
    api_url = "https://mempool.space/api/blocks/tip/height"

    def __init__(self):
        threading.Thread.__init__(self)
        self.closing = False

    def check_blockheight(self):
        response = requests.get(self.api_url)
        if 200 == response.status_code:
            blockheight = response.json()

            global current_data
            with lock:
                if current_data['blockheight'] != blockheight:
                    log(f"Got new blockheight {blockheight}")
                    current_data['blockheight'] = blockheight



    def run(self):
        return
        while not self.closing:
            if datetime.datetime.now() > self.next_check_time:
                try:
                    self.check_blockheight()
                except:
                    log("Exception when checking Blockheight")
                self.next_check_time = datetime.datetime.now() + self.check_interval
            else:
                time.sleep(0.5)

    def shutdown(self):
        self.closing = True



def refreshAll():
    log("refreshAll()")
    local_data = get_current_data()

    is_on = local_data['on']

    global displaying_data
    was_on = displaying_data['on']
    displaying_data = local_data.copy()

    if not is_on and was_on:
        log("Switched off, sending initial nixie setup")
        initialNixieSetup()
        return
    elif is_on and not was_on:
        log("Switched on, resetting sleep")
        output_on_pins()
        global last_function_time
        last_function_time = datetime.datetime.now()
        if function_buttons:
            displaying_data['function'] = 'function1'
            with lock:
                current_data['function'] = 'function1'

    update_tubes(refresh=True)


def update_tubes(refresh):
    if refresh:
        output_volume_pins()
    function = displaying_data['function'] 
    upper_function = function_configs[function]['upper']
    lower_function = function_configs[function]['lower']
    printed=False
    if upper_function is not None and upper_tubes['configs'] != []:
        printed |= upper_function(upper_tubes, refresh)
    if lower_function is not None and lower_tubes['configs'] != []:
        printed |= lower_function(lower_tubes, refresh)
    return printed

def check_mempool(tubes, refresh):
    local_data = get_current_data()
    global displaying_data

    printed = False
    if refresh or local_data['blockheight'] != displaying_data['blockheight']:
        print_lower_blockheight(local_data['blockheight'])
        printed = True
    if refresh or local_data['pending'] != displaying_data['pending'] or local_data['satvb'] != displaying_data['satvb']:
        print_upper_mempool(local_data['satvb'], local_data['pending'])

    if printed:
        displaying_data['blockheight'] = local_data['blockheight']
        displaying_data['pending'] = local_data['pending']
        displaying_data['satvb'] = local_data['satvb']
    return printed

def check_halving(tubes, refresh):
    local_data = get_current_data()
    global displaying_data

    printed = False
    if refresh or (local_data['blockheight'] != displaying_data['blockheight']):
        halving_number = int(local_data['blockheight'] / 210000)
        remaining_blocks = (halving_number+1)*210000 - local_data['blockheight']
        now = datetime.datetime.now()
        local_data['halving_date'] = now + datetime.timedelta(days=(remaining_blocks / 144))
        if refresh or (local_data['halving_date'].date != displaying_data['halving_date'].date):
            print_lower_date(local_data['halving_date'], True)
            printed = True
        local_data['percent'] = int(((210000 - remaining_blocks) / 210000) * 10000)
        if refresh or (displaying_data['percent'] != local_data['percent']):
            print_upper_percent(local_data['percent'])
            printed = True


    if printed:
        displaying_data['percent'] = local_data['percent']
        displaying_data['halving_date'] = local_data['halving_date']
        displaying_data['blockheight'] = local_data['blockheight']

    return printed

def check_sleep(refresh):
    if refresh:
        initialNixieSetup()
    return False


def auto_on():
    log(f"auto_on triggered, telling ticker to wake up...")
    with lock:
        if current_data['on'] and current_data['function'] == 'sleep':
            global function_changed
            function_changed = 1
            if function_buttons:
                current_data['function'] = 'function1'
            output_on_pins()

def auto_off():
    log(f"auto_off triggered, telling ticker to sleep...")
    with lock:
        current_data['autooff_triggered'] = True

def display_initial_ip(ip):
    octets = ip.split(".")
    if len(octets) != 4:
        return False
    for octet in octets:
        if not octet.isdigit():
            return False
        if len(octet) > 1 and octet[0] == "0":
            return False  # reject leading zeros like "01"
        if int(octet) > 255:
            return False

    def print_part(outputs, part_loc, asint):
        if asint == 0:
            outputs[part_loc-1]['value'] = 0
            return
        while asint > 0 and part_loc > 0:
            outputs[part_loc-1]['value'] = asint%10
            asint = int(asint/10)
            part_loc -= 1


    if upper_tubes['digits'] >=6:
        start_octect_index=0
        if lower_tubes['digits'] < 6:
            start_octet_index=2
        outputs = upper_tubes['configs'].copy()
        for output in outputs:
            output['value'] = 0xF if output['isNumber'] else 0x0
        print_part(outputs, 3, int(octets[start_octet_index]))
        print_part(outputs, int(upper_tubes['digits']), int(octets[start_octet_index+1]))
        sendbus(outputs, upper_tubes, refresh=True)
    if lower_tubes['digits'] >=6:
        outputs = lower_tubes['configs'].copy()
        for output in outputs:
            output['value'] = 0xF if output['isNumber'] else 0x0
        print_part(outputs, 3, int(octets[2]))
        print_part(outputs, int(lower_tubes['digits']), int(octets[3]))
        sendbus(outputs, lower_tubes, refresh=True)
    output_on_pins()
    time.sleep(10)

    initialNixieSetup()

    return True
    


load_config()

display_commas = str(config.get('display_commas', '1')).lower() in ("yes", "true", "1", "on")

if args.ip is not None:
    initialNixieSetup()
    display_initial_ip(args.ip)

stock_ticker = config.get("stock_ticker")
finnhub_thread = Finnhub(symbol=stock_ticker, finnhub_key=config.get("finnhub_key", ""))
if stock_ticker:
    finnhub_thread.start()
bitstamp_thread = Bitstamp()
bitstamp_thread.start()
mempool_thread = Mempool()
mempool_thread.start()

blockheight_thread = Blockheight()
blockheight_thread.start()

next_debug_time = datetime.datetime.now()
debug_interval = datetime.timedelta(seconds=10)
next_update_time = datetime.datetime.now()
update_interval = datetime.timedelta(milliseconds=400)
min_refresh_interval = datetime.timedelta(seconds=1)
if config.get("update_frequency_milliseconds"):
    update_interval = datetime.timedelta(milliseconds=int(config['update_frequency_milliseconds']))
on_time = config.get("on_time")
off_time = config.get("off_time")



def wait_time_sync():
    timeout = 60
    start = time.monotonic()
    while time.monotonic() - start < timeout:
        result = subprocess.run(
            ["timedatectl", "show", "-p", "NTPSynchronized", "--value"],
            capture_output=True,
            text=True)

        if result.stdout.strip() == "yes":
            log("Time is synced, can start schedules...")
            break

        log("Time is not synced, waiting...")
        time.sleep(1)



# wait until time is synced before starting timers
# otherwise they can fire immediately during sync

wait_time_sync()


if on_time:
    log(f"Will auto on at {on_time}")
    schedule.every().day.at(on_time).do(auto_on)
if off_time:
    log(f"Will auto off at {off_time}")
    schedule.every().day.at(off_time).do(auto_off)
    
protect_interval = datetime.timedelta(seconds=60)
next_protect_time = datetime.datetime.now() + protect_interval
initialNixieSetup()
displaying_data['on'] = False
onoff_changed=True
last_function_time=datetime.datetime.now()
#sleep_timeout = datetime.timedelta(minutes=540)
sleep_timeout = datetime.timedelta(minutes=540)
filecheck_interval = datetime.timedelta(seconds=1)
next_filecheck_time = datetime.datetime.now() + filecheck_interval

schedule.every(cathode_protect_minutes).minutes.do(cathode_protection)
schedule.every().day.at("02:00").do(nightly_protection)



def debug_output():
    #timestr = datetime.datetime.now().strftime("%Y%m%d %H:%M:%S")
    local_data = get_current_data()
    log(f"debug output: displaying_data_on={displaying_data['on']} function={displaying_data['function']} btc={local_data['btc']} btc_updates={local_data['btc_updates']}")

    #update digit usage in case they haven't changed between debugs
    update_digit_usage()

    #log(f"upper tube usage follows:")
    #FormatPrinter({float: "%.1f"}).pprint(upper_tubes['digit_usage'])
    #pprint(upper_tubes['digit_usage'])
    #log(f"lower tube usage follows:")
    #pprint(lower_tubes['digit_usage'])
    #FormatPrinter({float: "%.1f"}).pprint(lower_tubes['digit_usage'])


def clean_shutdown():
    finnhub_thread.shutdown()
    bitstamp_thread.shutdown()
    mempool_thread.shutdown()
    blockheight_thread.shutdown()

    time.sleep(1)
    initialNixieSetup()
    if LIVE:
        GPIO.cleanup()

    log("Quitting")
    quit()   


function_configs = {
    'function1' :
    {
        'upper' : print_upper_btc,
        'lower' : print_lower_ethbtc
    },
    'function2' :
    {
        'upper' : print_mempool,
        'lower' : print_blockheight
    },
    'function3' :
    {
        'upper' : print_halving_percent,
        'lower' : print_halving_date
    },
    'function4' :
    {
        'upper' : print_time,
        'lower' : print_current_date
    },
    'sleep' :
    {
        'upper' : print_blank,
        'lower' : print_blank
    }

}

function_lookups = {
    'lower': {
        'btc': print_lower_btc,
        'ethbtc' : print_lower_ethbtc,
        'blockheight': print_blockheight,
        'halving_date': print_halving_date,
        'time': print_time,
        'date': print_current_date,
        'stock_price': print_stock_price,
        'blank': print_blank,
        'sleep': print_blank,
    },
    'upper' : {
        'btc' : print_upper_btc,
        'blockheight' : print_blockheight,
        'mempool_info' : print_mempool,
        'halving_pct' : print_halving_percent,
        'halving_date' : print_halving_date,
        'time' : print_time,
        'date' : print_current_date,
        'stock_price' : print_stock_price,
        'blank': print_blank,
        'sleep': print_blank,
    }
}

for function_name, functions in function_configs.items():
    for tubeset in ['upper', 'lower']:
        config_name = f"{function_name}_{tubeset}"
        if function_name == 'sleep':
            continue
        desired_function = config.get(config_name)
        if desired_function and desired_function in function_lookups[tubeset]:
            function_configs[function_name][tubeset] = function_lookups[tubeset][desired_function]
            log(f"User selected {desired_function} for {config_name}")
        else:
            log(f"ERROR:  user tried to select non-existent function with config {config_name}: {desired_function}")


try:
    # Main loop
    while not exiting:
        printed=False
        local_data = get_current_data()

        # need to do this outside of if/elif because otherwise can trigger while off and autooff_triggered set and waiting for turn on manually...
        if local_data['autooff_triggered']:
            with lock:
                current_data['function'] = 'sleep'
                displaying_data['function'] = 'sleep'
                current_data['autooff_triggered'] = False
            log("Going to sleep because autooff triggered")
            initialNixieSetup()

        if not displaying_data['on']:
            if onoff_changed:
                printed = check_new_onoff()
            time.sleep(0.001)
        elif function_changed:
            printed = check_new_function()
        elif volume_changed:
            printed = check_new_volume()
        elif tone_changed:
            printed = check_new_tone()
        elif onoff_changed:
            printed = check_new_onoff()
        else:
            refresh=False
            #if(datetime.datetime.now() >= next_refresh_time):
                #refresh=True
            #else:
                #refresh=False
            printed = update_tubes(refresh=refresh)
            time.sleep(0.001)

        if(datetime.datetime.now() >= next_debug_time):
            debug_output()
            next_debug_time = datetime.datetime.now() + debug_interval

        if printed:
            next_refresh_time = datetime.datetime.now() + min_refresh_interval
            next_update_time = datetime.datetime.now() + update_interval
            while(datetime.datetime.now() < next_update_time):
                time.sleep(0.01)

        schedule.run_pending()

    else:
        clean_shutdown()


except KeyboardInterrupt:
    log("Got keyboardinterrupt, attempting clean shutdown")
    clean_shutdown()

