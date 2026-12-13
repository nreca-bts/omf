"""Use the solved opening energy for REopt 0.59.2 outage simulations."""
function outage_inputs(results, inputs, dispatch)
	storage = get(results, "ElectricStorage", nothing)
	if isnothing(storage) || storage["size_kwh"] == 0 || storage["size_kw"] == 0
		return results
	end

	# The annual report rounds SOC to three decimals. That can change which
	# hour first fails. Index 0 holds the fixed or optimized initial charge.
	b = "ElectricStorage"
	capacity = value(dispatch[:dvStorageEnergy][b])
	energy = dispatch[:dvStoredEnergy]
	opening = [value(energy[b, t-1]) / capacity for t in inputs.time_steps]

	# The simulator spends AC kWh and applies round-trip losses to incoming
	# energy. Scale capacity once so the same fractions describe deliverable kWh.
	adjusted = copy(storage)
	adjusted["soc_series_fraction"] = clamp!(opening, 0.0, 1.0)
	adjusted["size_kwh"] = capacity * inputs.s.storage.attr[b].discharge_efficiency
	adjusted["size_kw"] = value(dispatch[:dvStoragePower][b])
	return merge(results, Dict("ElectricStorage" => adjusted))
end
