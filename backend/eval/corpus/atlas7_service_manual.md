# Atlas-7 Picking Robot — Service Manual (excerpt)

## Safety

Always set the robot to maintenance mode from Helios Orbit before opening any cover. Maintenance mode removes power from the drive motors and the vacuum pump. The emergency stop button on the mast cuts all power except the controller; it does not discharge the battery. Wear insulated gloves when working near the battery connector, which carries 48 volts.

## Scheduled Maintenance

Clean the lidar window every 250 operating hours with a dry microfibre cloth; never use alcohol, which damages the anti-reflective coating. Replace the suction cups of the gripper every 1,000 operating hours or earlier if they show cracks. The drive wheels have a service life of 6,000 operating hours. The battery should be replaced when its capacity drops below 80% of the nominal 3.2 kWh, which typically happens after 1,800 charge cycles.

## Error Codes

Error E-2107 means the vacuum pressure did not reach the threshold within 400 milliseconds. Check the suction cup for cracks and the vacuum hose for kinks, then run the gripper self-test.

Error E-3301 indicates that the robot could not localise itself for more than ten seconds. Clean the lidar window and verify that reflective markers have not been moved or covered.

Error E-4012 indicates a lidar communication timeout between the sensor and the controller. Power-cycle the robot; if the error persists, reseat the M12 cable at the top of the mast and update the lidar firmware to version 3.8 or later.

Error E-5520 is raised when the battery temperature exceeds 55 °C. Stop the robot, move it out of direct sunlight or away from heat sources and let it cool for at least 30 minutes before charging.

## Firmware Updates

Firmware is distributed through Helios Orbit. Updates are installed during charging and take about twelve minutes. A robot never updates while carrying an item. The current controller firmware is version 7.4, released in November 2024, which added support for the Atlas-8 gripper.

## Warranty

The Atlas-7 is covered by a 24-month warranty on parts and labour from the date of installation. Robots leased through Helios Flex are covered for the full lease. The warranty does not cover suction cups, wheels or damage caused by cleaning the lidar window with alcohol.
