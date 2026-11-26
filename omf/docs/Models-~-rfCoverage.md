### Overview

This model provides an interactive visualization of radio frequency coverage from a tower to assist with communications planning. 

The calculation is done by SPLAT!, which uses the Longley-Rice Irregular Terrain Model. The `splat` and `srtm2sdf` programs must be installed on the server running OMF; if they are missing, OMF tries to install them automatically on Ubuntu Linux and macOS, and otherwise the run stops with an error. One tower is analyzed per run.

### Walkthrough

##### Defining the inputs:

![](images/RFCoverageInputs.png)

Latitude and Longitude (`towerLatitude`, default 36.42708056; `towerLongitude`, default 103.48500000): set the location of the tower in decimal degrees. Latitude is degrees North. Longitude is degrees **West, entered as a positive number** (the SPLAT! convention); the form does not accept a minus sign. For example, the default 103.485 means 103.485 degrees W, in north-eastern New Mexico. Only locations in the Northern and Western hemispheres can be entered.

Height (Meters) (`towerHeight`, default 50 m): height of the transmitting antenna above ground. A higher tower will allow the signal to propagate further in the case of terrain interference.

Frequency (MHz) (`frequency`, default 900 MHz): Enter a frequency between 20MHz and 20GHz. A lower frequency will propagate further and experience less path loss.

Polarization (`polarization`, default 0): This model uses linear polarization for the antenna and can be set to 0 for a horizontal plane and 1 for a vertical plane. Other numbers are accepted by the form but are not valid.

Analysis Type (`analysisType`, default Recieved Power): There are four types of analysis that can be run.

Line of sight analysis displays a geometric line of sight coverage map - that is to say where the signal path is not blocked. With Sea Level topography only the curvature of the earth is considered; terrain is considered only with Digital Elevation Model.

Path loss analysis displays the expected signal level in decibels. The colors on the map correspond to the dB scale in the bottom left.

Field Strength analysis displays field strength contours referenced to decibels over one microvolt per meter dBuV/m. This analysis takes into account the Effective Radiated Power input.

Received power analysis displays the power level contours in decibels over one milliwatt (dBm). This analysis takes into account the Effective Radiated Power input.

Topography (`elevation`, default Sea Level): there are two topography options.
Sea Level: This options does not take into account terrain interference on the signal. It runs more quickly than the Digital Elevation Model and is a good check to run first. 

Digital Elevation Model: This option does take into account terrain interference on the signal. This option takes longer and pulls in terrain information for the geographic area covered based on the latitude and longitude inputs. On each run the model downloads USGS SRTM3 (version 2.1, North America) elevation tiles covering about 2 degrees of latitude and 3 degrees of longitude on each side of the tower (a block of 5 x 7 one-degree tiles), limited to 10-60 degrees N and 43-180 degrees W. A tile the USGS server does not return is skipped without a message, so if no tiles are returned the result is the same as Sea Level. If the server cannot be reached at all, the run stops with an error.

Effective Radiated Power (Watts) (`erp`, default 30000 W) is used in calculations for field strength and received power calculations. It has no effect on line of sight or path loss.

The following settings are fixed and cannot be changed on the form:

* Receiver height: 10 m
* Earth dielectric constant: 15; earth conductivity: 0.005 S/m
* Atmospheric bending constant: 301 N-units
* Radio climate: continental temperate
* Reliability: 50% of locations, 90% of the time

##### Outputs:
The model generates a coverage map image and displays it on top of a map, centered on the tower, at 75% opacity. Path loss, field strength, and received power analysis will also generate a scale to reference in the bottom left (dB, dBuV/m or dBm). Line of sight has no scale; a broken image may appear in the scale position. A distance scale bar is also shown in the bottom left. The map is interactive. Use the +/- buttons in the top left to zoom. Click and drag with the mouse to pan around the map.

The model's output files include `siteLocation.qth` (tower site), `siteLocation.lrp` (propagation settings), `coverageMap.ppm` and `coverageMap.png` (coverage image), `coverageMap.kml` (image bounds), and for the three scaled analyses `coverageMap-ck.ppm` and `rfScale.png` (the scale).

Examples:

Line of sight
![](images/RFlineOfSite.png)

Path loss
![](images/RFpathLoss.png)

Recieved power
![](images/RFrecievedPower.png)

Field strength
![](images/RFfieldStrength.png)

Field strength analysis with sea level topography 
![](images/RFseaLevel.png)