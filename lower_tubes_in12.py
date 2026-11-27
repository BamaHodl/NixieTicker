left_device = 0x22
right_device = 0x21
lower_tubes = {
    'left_device' : 0x22,
    'right_device' : 0x21,
    'digits': 7,
    'dots' : 
    [
        { 'location': 4, 'shift' : 0 },
        { 'location': 2, 'shift' : 1 }
    ],
    'upper_dots' : None,
    'commas' :
    [
        { 'location': 6, 'shift' : 2 },
        { 'location': 3, 'shift' : 3 }
    ],
    'configs':
    [
        { 'device' : left_device, 'address' : 0x14, 'shift' : 0, 'usedSinceProtect': 0, 'usedToday': 0, 'isNumber': 1},
        { 'device' : left_device, 'address' : 0x15, 'shift' : 4, 'usedSinceProtect': 0, 'usedToday': 0, 'isNumber': 1},
        { 'device' : left_device, 'address' : 0x15, 'shift' : 0, 'usedSinceProtect': 0, 'usedToday': 0, 'isNumber': 1},
        { 'device' : right_device, 'address' : 0x14, 'shift' : 4, 'usedSinceProtect': 0, 'usedToday': 0, 'isNumber': 1},
        { 'device' : right_device, 'address' : 0x14, 'shift' : 0, 'usedSinceProtect': 0, 'usedToday': 0, 'isNumber': 1},
        { 'device' : right_device, 'address' : 0x15, 'shift' : 4, 'usedSinceProtect': 0, 'usedToday': 0, 'isNumber': 1},
        { 'device' : right_device, 'address' : 0x15, 'shift' : 0, 'usedSinceProtect': 0, 'usedToday': 0, 'isNumber': 1},
        { 'device' : left_device, 'address' : 0x14, 'shift' : 4, 'usedSinceProtect': 0, 'usedToday': 0, 'isNumber': 0}
    ],
    'dot_index' : 6,
    'volume_index' : None,
    'function_buttons' : False
}

