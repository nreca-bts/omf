# julia --project=omf/solvers/reopt_jl/REoptSolver tests/reopt_solution_status.jl
using Test, JuMP, Logging
import REopt
using REoptSolver: case_result, failed_cases, solve_cases

# Exercise report extraction from the existing model without another solver run.
struct TestInputs
    s::NamedTuple
    techs::NamedTuple
end
TestInputs(; offgrid=false) = TestInputs((settings=(off_grid_flag=offgrid,),), (pv=String[],))
REopt.BAUInputs(p::TestInputs) = p
REopt.run_reopt(pair::Tuple{JuMP.Model,TestInputs}) = first(pair)
REopt.combine_results(::TestInputs, before, after, scenario) = merge(after, Dict("Financial" => Dict{String,Float64}()))
REopt.proforma_results(::TestInputs, result) = Dict("offtaker_annual_free_cashflows" => [1.0, 2.0])
REopt.reopt_results(m, ::TestInputs) = Dict{String,Any}("capacity" => value(m[:capacity]))

function stopped_model(stop, primal=MOI.FEASIBLE_POINT; gap=0.12)
    mock = MOI.Utilities.MockOptimizer(MOI.Utilities.Model{Float64}())
    model = direct_model(mock)
    @variable(model, capacity)
    if isnothing(primal)
        MOI.Utilities.mock_optimize!(mock, stop)
    else
        MOI.Utilities.mock_optimize!(mock, stop, (primal, [41.0]))
    end
    MOI.set(mock, MOI.SolveTimeSec(), 2.6)
    isnothing(gap) || MOI.set(mock, MOI.RelativeGap(), gap)
    return model
end

@testset "Use only confirmed feasible incumbents" begin
    logger = global_logger()
    REopt.instantiate_logger()
    try
        for stop in (MOI.NODE_LIMIT, MOI.ITERATION_LIMIT, MOI.OBJECTIVE_LIMIT, MOI.SOLUTION_LIMIT)
            model = stopped_model(stop)
            report = case_result(model, TestInputs(), model)
            @test report["capacity"] == 41.0
            @test report["status"] == "suboptimal"
            @test report["termination_status"] == string(stop)
            @test report["primal_status"] == "FEASIBLE_POINT"
            @test report["relative_gap"] == 0.12
        end
        for (stop, status) in ((MOI.OPTIMAL, "optimal"), (MOI.TIME_LIMIT, "timed-out"))
            raw = Dict{String,Any}("status" => status)
            @test case_result(stopped_model(stop; gap=nothing), nothing, raw) === raw
            @test raw["status"] == status
            @test !haskey(raw, "relative_gap")
        end
        for point in (nothing, MOI.NO_SOLUTION, MOI.NEARLY_FEASIBLE_POINT, MOI.INFEASIBLE_POINT)
            @test isnothing(case_result(stopped_model(MOI.TIME_LIMIT, point), nothing, Dict("status" => "timed-out")))
        end
        for stop in (MOI.INFEASIBLE, MOI.DUAL_INFEASIBLE, MOI.NUMERICAL_ERROR, MOI.OTHER_ERROR)
            model = stopped_model(stop)
            @test isnothing(case_result(model, TestInputs(), model))
        end
        limited = stopped_model(MOI.ITERATION_LIMIT)
        optimal = stopped_model(MOI.OPTIMAL; gap=0.0)
        pair = solve_cases(limited, optimal, TestInputs())
        @test pair["status"] == "optimal"
        @test pair["status_bau"] == "suboptimal"
        @test pair["termination_status_bau"] == "ITERATION_LIMIT"
        @test pair["primal_status_bau"] == "FEASIBLE_POINT"
        @test pair["relative_gap_bau"] == 0.12
        missing = stopped_model(MOI.TIME_LIMIT, nothing)
        for (a,b,case) in ((limited, missing, "proposed design"), (missing, optimal, "existing system"))
            failed = solve_cases(a, b, TestInputs())
            @test failed["status"] == "error"
            @test occursin("time limit without a feasible solution for the $case.", string(failed["Messages"]))
        end
        failed = solve_cases(stopped_model(MOI.INFEASIBLE, nothing), optimal, TestInputs())
        @test occursin("REopt scenarios solved either with errors or non-optimal solutions.", string(failed["Messages"]))
        @test pair["Financial"]["offtaker_annual_free_cashflows"] == [1.0, 2.0]
        isolated = solve_cases(limited, missing, TestInputs(offgrid=true))
        @test isolated["status"] == "suboptimal"
        @test !haskey(isolated, "status_bau")

        model = stopped_model(MOI.TIME_LIMIT)
        failure = Dict("status" => "error", "Messages" => Dict("errors" => ["raw error"]))
        @test isnothing(case_result(model, nothing, failure))
        @test isnothing(case_result(model, nothing, merge(failure, Dict("status" => "timed-out"))))
        @test "raw error" in failed_cases("pair failed", model, failure)["Messages"]["errors"]
    finally
        global_logger(logger)
    end
end
