"""Translate annual closing SOC and internal kWh to REopt 0.59.2 outage inputs."""
function outage_inputs(results, inputs)
	storage = get(results, "ElectricStorage", nothing)
	if isnothing(storage) || storage["size_kwh"] == 0 || storage["size_kw"] == 0
		return results
	end

	# An outage at t begins before dispatch at t. Only an optimized initial
	# SOC is constrained to equal the final annual SOC.
	battery = inputs.s.storage.attr["ElectricStorage"]
	opening = circshift(storage["soc_series_fraction"], 1)
	if !battery.optimize_soc_init_fraction
		opening[1] = battery.soc_init_fraction
	end

	# The simulator spends AC kWh and applies round-trip losses to incoming
	# energy. Scale capacity once so the same fractions describe deliverable kWh.
	adjusted = copy(storage)
	adjusted["soc_series_fraction"] = clamp!(opening, 0.0, 1.0)
	adjusted["size_kwh"] *= battery.discharge_efficiency
	return merge(results, Dict("ElectricStorage" => adjusted))
end
