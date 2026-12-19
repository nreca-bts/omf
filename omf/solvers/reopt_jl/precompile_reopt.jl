import JSON
import REoptSolver

# Exercise the installed package with a private, offline scenario. Keep the
# full year of dispatch, the baseline solve and all 8,760 outage starts.
mktempdir() do dir
    fixtures = joinpath(@__DIR__, "testFiles")
    scenario = JSON.parsefile(joinpath(fixtures, "julia_default.json"))
    scenario["ElectricLoad"]["path_to_csv"] = joinpath(fixtures, "loadShape.csv")

    # Supply the series normally retrieved from PVWatts and Cambium.
    day = [zeros(6); 0.1; 0.25; 0.45; 0.65; 0.8; 0.9; 0.9; 0.8; 0.65; 0.45; 0.25; 0.1; zeros(6)]
    scenario["PV"]["production_factor_series"] = repeat(day, 365)
    scenario["ElectricUtility"] = Dict(
        "emissions_factor_series_lb_CO2_per_kwh" => [1.0],
        "renewable_energy_fraction_series" => [0.2],
    )

    # Fixed sizes limit the work spent optimizing the trace itself and
    # guarantee that the storage outage calculation runs.
    pv = scenario["PV"]
    battery = scenario["ElectricStorage"]
    pv["min_kw"] = pv["max_kw"] = 50.0
    battery["min_kw"] = battery["max_kw"] = 25.0
    battery["min_kwh"] = battery["max_kwh"] = 50.0
    open(joinpath(dir, "Scenario_test_POST.json"), "w") do file
        JSON.print(file, scenario)
    end

    REoptSolver.run(dir, true, false, 300, "")
    results = JSON.parsefile(joinpath(dir, "results.json"))
    @assert results["status"] == "optimal"
    @assert isfinite(results["Financial"]["lcc_bau"])
    outage = JSON.parsefile(joinpath(dir, "resultsResilience.json"))
    @assert length(outage["resilience_by_time_step"]) == 8760
end
