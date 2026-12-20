pin_maps = {
    'tone' : { 
        14 : "precision0",
        15 : "precision1",
        18 : "precision2",
        23 : "precision3"
        },
    'volume' : {
        24 : "volume0",
        25 : "volume1",
        8 : "volume2",
        7 : "volume3"
    },
    'function' : {
        5 : "function1",
        6 : "function2",
        13 : "function3",
        19 : "function4"
    },
    'onoff' : {
        27 : "onoff"
    }
}

other_pins = {
    'volume_output' : {
        'volume0' : {
            'on' : [],
            'off' : [9,11],
        },
        'volume1' : {
            'on' : [9],
            'off' : [11],
        },
        'volume2' : {
            'on' : [11],
            'off' : [9],
        },
        'volume3' : {
            'on' : [9,11],
            'off' : [],
        },

    },
    'reset_switch' : {
        'out' : 17,
        'in' : 10,
    },
}


function_buttons = False
nixiePower_pin = 21

