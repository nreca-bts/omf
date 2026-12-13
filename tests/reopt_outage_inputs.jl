# julia --project=omf/solvers/reopt_jl/REoptSolver tests/reopt_outage_inputs.jl
using Test
using REopt: simulate_outages
using REoptSolver: outage_inputs

@testset "Annual storage to outage simulation" begin
    battery = (charge_efficiency=0.8, discharge_efficiency=0.9)
    inputs(b, n) = (s=(storage=(attr=Dict("ElectricStorage" => b),),), time_steps=1:n)
    # JuMP.value also accepts numeric constants. Use the same storage and time
    # indices as the solved model, including the initial energy at time zero.
    function dispatch(initial, closing; kwh=100.0, kw=10.0)
        b = "ElectricStorage"
        energy = Dict((b, t) => kwh * closing[t] for t in eachindex(closing))
        energy[b, 0] = kwh * initial
        return Dict(:dvStoredEnergy => energy, :dvStorageEnergy => Dict(b => kwh),
                    :dvStoragePower => Dict(b => kw))
    end
    storage = Dict{String,Any}("size_kw" => 10.0, "size_kwh" => 100.0,
                               "soc_series_fraction" => [0.58, 0.5, 0.2])
    results = Dict("ElectricStorage" => storage, "PV" => Dict("size_kw" => 6.0))
    original = deepcopy(results)
    series = storage["soc_series_fraction"]
    adjusted = outage_inputs(results, inputs(battery, 3), dispatch(0.5, series))
    @test adjusted["ElectricStorage"]["soc_series_fraction"] == [0.5, 0.58, 0.5]
    @test adjusted["ElectricStorage"]["size_kwh"] ≈ 90.0
    @test adjusted["ElectricStorage"]["size_kw"] == 10.0
    @test adjusted["PV"] === results["PV"]
    @test results == original

    # Hold the initial charge fixed while varying grid charging between 0 and 10 kW.
    # An outage already in progress cannot use that grid energy.
    function simulate(first_close, solar; load=ones(8760), config=battery)
        closing = fill(0.5, 8760)
        closing[1] = first_close
        closing[end-1] = 0.2
        annual = Dict("ElectricStorage" => merge(storage, Dict("soc_series_fraction" => closing)))
        input = outage_inputs(annual, inputs(config, 8760), dispatch(0.5, closing))["ElectricStorage"]
        return simulate_outages(;
            batt_kw=input["size_kw"], batt_kwh=input["size_kwh"],
            init_soc=input["soc_series_fraction"], critical_loads_kw=load,
            pv_kw_ac_hourly=solar,
            batt_roundtrip_efficiency=config.charge_efficiency * config.discharge_efficiency
        )["resilience_by_time_step"]
    end
    charged = simulate(0.58, zeros(8760))
    @test charged[1] == simulate(0.5, zeros(8760))[1] == 45
    @test charged[2] == 52
    @test charged[end] == 18
    # Hour 8760 wraps to hour 1. Solar covers that hour and the 5 kWh
    # surplus adds 5 * 0.8 * 0.9 = 3.6 kWh of deliverable energy.
    solar = zeros(8760)
    solar[1] = 6
    @test simulate(0.58, solar)[end] == 22
    solar[1] = 50  # Only 10 kW can enter the inverter.
    @test simulate(0.58, solar)[end] == 26
    load = ones(8760)
    load[1] = 11  # Even a half-full battery cannot supply 11 kW.
    @test simulate(0.58, zeros(8760); load=load)[1] == 0

    # Equal round-trip efficiencies do not imply equal available energy.
    swapped = merge(battery, (charge_efficiency=0.9, discharge_efficiency=0.8))
    @test simulate(0.58, zeros(8760); config=swapped)[1] == 40

    cyclic = dispatch(series[end], series)
    @test outage_inputs(results, inputs(battery, 3), cyclic)["ElectricStorage"]["soc_series_fraction"] == [0.2, 0.58, 0.5]

    # Both end-of-hour values display as 25%. Rounding before simulation
    # would turn one deficit into a pass and one pass into a deficit.
    eta = 0.96 * sqrt(0.975)
    config = (charge_efficiency=eta, discharge_efficiency=eta)
    for (used, demand, expected) in [(1.0003, 1.0, 0), (0.9998, 1.0002, 1)]
        soc = 0.5 - used / (4.22 * eta)
        reported = round(soc, digits=3)
        @test reported == 0.25
        annual = Dict("ElectricStorage" => Dict{String,Any}(
            "size_kw" => 2.0, "size_kwh" => 4.22, "soc_series_fraction" => fill(reported, 8760)))
        solved = dispatch(0.5, fill(soc, 8760); kwh=4.22, kw=2.0)
        input = outage_inputs(annual, inputs(config, 8760), solved)["ElectricStorage"]
        survived = simulate_outages(;
            batt_kw=input["size_kw"], batt_kwh=input["size_kwh"],
            init_soc=input["soc_series_fraction"], critical_loads_kw=fill(demand, 8760),
            batt_roundtrip_efficiency=eta^2
        )["resilience_by_time_step"]
        @test survived[2] == expected
    end

    no_battery = Dict("PV" => results["PV"])
    @test outage_inputs(no_battery, inputs(battery, 3), nothing) === no_battery
    for zero_field in ("size_kw", "size_kwh")
        idle = Dict("ElectricStorage" => merge(storage, Dict(zero_field => 0.0, "soc_series_fraction" => [])))
        @test outage_inputs(idle, inputs(battery, 3), nothing) === idle
    end
end
