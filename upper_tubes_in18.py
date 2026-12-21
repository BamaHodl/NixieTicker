left_device = 0x24
right_device = 0x23
upper_tubes = {
    'left_device' : left_device,
    'right_device' : right_device,
    'digits': 6,
    'dots' : 
    [
        { 'location': 4, 'shift' : 2 },
        { 'location': 2, 'shift' : 0 }
    ],
    'upper_dots' : 
    [
        { 'location': 4, 'shift' : 3 },
        { 'location': 2, 'shift' : 1 }
    ],
    'commas' : None,
    'configs': 
    [
        { 'device' : left_device, 'address' : 0x15, 'shift' : 4, 'usedSinceProtect': 0, 'usedToday': 0, 'isNumber': 1},
        { 'device' : left_device, 'address' : 0x15, 'shift' : 0, 'usedSinceProtect': 0, 'usedToday': 0, 'isNumber': 1},
        { 'device' : right_device, 'address' : 0x14, 'shift' : 4, 'usedSinceProtect': 0, 'usedToday': 0, 'isNumber': 1},
        { 'device' : right_device, 'address' : 0x14, 'shift' : 0, 'usedSinceProtect': 0, 'usedToday': 0, 'isNumber': 1},
        { 'device' : right_device, 'address' : 0x15, 'shift' : 4, 'usedSinceProtect': 0, 'usedToday': 0, 'isNumber': 1},
        { 'device' : right_device, 'address' : 0x15, 'shift' : 0, 'usedSinceProtect': 0, 'usedToday': 0, 'isNumber': 1},
        { 'device' : left_device, 'address' : 0x14, 'shift' : 0 , 'usedSinceProtect': 0, 'usedToday': 0, 'isNumber': 0},
        { 'device' : left_device, 'address' : 0x14, 'shift' : 4 , 'usedSinceProtect': 0, 'usedToday': 0, 'isNumber': 0}
    ],
    'dot_index' : 6,
    'volume_index' : 7
}


