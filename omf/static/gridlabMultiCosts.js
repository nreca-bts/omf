// The capacity tariff is monthly, energy is billed per kWh, and O&M is annual.
function gridlabMultiBill(stamps, power, hours, energyRate, capacityRate) {
	const months = new Map()
	const keys = power.map((watts, i) => {
		const key = stamps[i].slice(0, 7)
		const month = months.get(key) || { peak: 0, energy: 0, count: 0 }
		month.peak = Math.max(month.peak, watts)
		month.energy += watts / 1000 * hours * energyRate
		month.count++
		months.set(key, month)
		return key
	})
	let capacity = 0, energy = 0
	for (const month of months.values()) {
		month.capacity = month.peak / 1000 * capacityRate
		capacity += month.capacity
		energy += month.energy
	}
	return {
		capacity, energy,
		capacitySeries: keys.map(key => months.get(key).capacity / months.get(key).count),
		energySeries: keys.map(key => months.get(key).energy / months.get(key).count),
		annual: 12 * capacity / months.size + 365 * 24 * energy / (power.length * hours)
	}
}

function gridlabMultiSavings(base, study) {
	const premium = study.capital - base.capital
	const annual = base.annual - study.annual
	return {
		annual, firstYear: annual - premium,
		payback: premium <= 0 ? 0 : annual > 0 ? premium / annual : null,
		cumulative: Array.from({ length: 30 }, (_, year) => year * annual - premium)
	}
}
