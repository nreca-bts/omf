"""Steady-state IEEE 1547-2018 inverter curves for OpenDSS planning studies."""

import math


MODES = {
	'voltVar': 'Volt–VAR',
	'voltWatt': 'Volt–watt',
	'voltVarWatt': 'Volt–VAR and volt–watt',
}


def settings(inputs):
	"""Missing or fixed selects the original point of operation."""
	mode = inputs.get('inverterControl', 'fixed')
	if mode == 'fixed':
		return None
	if mode not in MODES:
		raise ValueError('Choose fixed output, volt–VAR, volt–watt or both inverter controls.')
	try:
		ratio = float(inputs.get('inverterKvaRatio', 1.1))
	except (ValueError, TypeError):
		ratio = math.nan
	if not 1 <= ratio <= 2:
		raise ValueError('Enter an inverter kVA to available kW ratio between 1 and 2.')
	return dict(mode=mode, label=MODES[mode], ratio=ratio)


def terminalPu(voltages):
	"""Check each measured phase before averaging for the inverter curve."""
	if not voltages or any(not .5 <= v <= 2 for v in voltages):
		raise ValueError('Inverter terminal voltage is outside the 0.5–2 pu constant-power study range.')
	return sum(voltages) / len(voltages)


def target(pu, available, control, dispatch=1):
	"""Complex kW + j kvar injected. Use reactive priority within the kVA circle."""
	kva = available * control['ratio']
	q = 0.0
	if control['mode'] in ('voltVar', 'voltVarWatt'):
		# Category B, 1 pu reference, 2% deadband on either side and 44% of S at ±8%.
		deviation = max(.98 - pu, 0) - max(pu - 1.02, 0)
		q = kva * .44 * max(-1, min(1, deviation / .06))
	if control['mode'] in ('voltWatt', 'voltVarWatt'):
		# Assume a minimum output of 20% of available kW at 1.10 pu and above.
		dispatch = min(dispatch, max(.20, 1 - .8 * (pu - 1.06) / .04))
	return complex(min(dispatch * available, math.sqrt(kva**2 - q**2)), q)


def settle(solve, available, control, dispatch=1):
	"""Close the loop on local voltage, leaving the caller's final solve at the reported P and Q.

	solve(complex kW + j kvar) solves the feeder and returns a list of phase voltages in pu.
	Use a secant step on the scalar voltage residual to avoid cycling on steep curves.
	"""
	if not math.isfinite(available) or available < 0 or not 0 < dispatch <= 1:
		raise ValueError('Inverter control needs finite nonnegative kW and a dispatch above 0 and at most 100%.')
	reference = 1.0
	previous = None
	for iteration in range(1, 31):
		power = target(reference, available, control, dispatch)
		measured = terminalPu(solve(power))
		if abs(target(measured, available, control, dispatch) - power) <= 1e-5 * available:
			return dict(kw=power.real, kvar=power.imag, pu=measured, curtailed_kw=available - power.real,
				iterations=iteration)
		error = measured - reference
		step = error
		if previous is not None:
			lastReference, lastError = previous
			if error != lastError:
				factor = (lastReference - reference) / (error - lastError)
				step *= max(.05, min(1, factor))
		previous = reference, error
		reference += step
	raise ValueError('Inverter voltage control did not converge after 30 OpenDSS solves.')
