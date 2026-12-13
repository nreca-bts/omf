## Feeder voltage distortion and protection

Use **feederQuality** to screen a bus for harmonic voltages, interrupting duty and fuse saving. The study solves a static OpenDSS circuit. Use actual equipment data and have a protection engineer verify the results before selecting devices or changing settings.

### Run the example

1. Open **New Model → feederQuality**. The example uses bus `735` on IEEE 37. Enter a bus name without node suffixes when changing circuits.
2. Set the interrupting rating in kA, the required time margin in milliseconds and the voltage distortion limit in percent. The defaults are 5 kA, 20 ms and 5%.
3. Enter load current at orders 3, 5, 7, 11 and 13 as percentages of the fundamental. The example uses 3%, 5%, 4%, 1% and 0.5%. Run the study.
4. Review the shaded results and download `output_deviceDuty.csv`. The example's highest symmetrical fault current is about 1,815 A, or 36.3% of the rating. At that current the 15.4 ms fast margin falls short of the requested 20 ms, while the delayed margin is about 185 ms.

### Voltage distortion

OpenDSS solves the fundamental and each selected frequency. All loads use the same current spectrum with zero specified phase angles. The table reports RMS volts to ground for individual phase nodes and between phases for pairs. Use phase pairs for a delta load. The reported THD is 100 times the root sum of squares of the five harmonic voltages divided by the fundamental. A missing reference prevents calculation. Other orders, measured phase diversity and changes over time can affect actual distortion.

### Fault current and device duty

The OpenDSS fault study supplies the bus open-circuit voltages and short-circuit impedance matrix. For a single phase to ground the model divides that phase's voltage by its driving-point impedance. For a phase pair it uses the voltage difference and the sum of the two self impedances minus both mutual terms. For a bus with three phase terminals it also reports the largest current with all three grounded.

These are symmetrical RMS estimates for bolted faults. Duty above 100% exceeds the entered interrupting rating. The screen assumes both devices see the full bus fault current. Check actual through-current, fault impedance, source contributions, asymmetry and peak duty separately.

### Time-current curves

Replace the illustrative CSV with manufacturer data on a common current axis. Include the following header, then 2 to 2,000 rows. Current in amperes must be positive and strictly increasing. Times in seconds must be positive and minimum melt must be at or before total clearing.

```csv
current_A,fast_clear_s,fuse_melt_s,fuse_clear_s,slow_trip_s
100,0.3,5,8,12
200,0.15,1.5,2.4,4
```

The plot uses logarithmic axes. The model interpolates in log current and log time between points and reports **Outside curve** beyond them. Fast margin is fuse minimum melt time minus the upstream device's fast clearing time. Delayed margin is upstream slow trip time minus fuse total clearing time. Each gap must be positive and meet the requested margin. The screen excludes repeated shots, fuse heating and device tolerances.
