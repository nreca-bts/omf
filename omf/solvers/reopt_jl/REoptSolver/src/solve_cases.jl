# REopt 0.59.2 returns a model rather than a report for most early exits.
# Only use its current primal solution at a known solver limit. A result count
# alone could instead refer to a ray or an infeasible point.
function case_result(m, inputs, raw)
    if raw !== m && !(raw isa AbstractDict && get(raw, "status", nothing) in ("optimal", "timed-out"))
        return nothing
    end
    stop = termination_status(m)
    if !(stop in (MOI.OPTIMAL, MOI.TIME_LIMIT, MOI.ITERATION_LIMIT, MOI.NODE_LIMIT,
                  MOI.SOLUTION_LIMIT, MOI.OBJECTIVE_LIMIT)) ||
            result_count(m) == 0 || primal_status(m) != MOI.FEASIBLE_POINT
        return nothing
    end
    if raw === m
        # Use REopt's own result extraction, without running optimize! again.
        report = REopt.reopt_results(m, inputs)
        report["solver_seconds"] = solve_time(m)
        report["Messages"] = REopt.logger_to_dict()
    else
        report = raw
    end
    isempty(get(get(report, "Messages", Dict()), "errors", [])) || return nothing
    report["status"] = stop == MOI.OPTIMAL ? "optimal" : stop == MOI.TIME_LIMIT ? "timed-out" : "suboptimal"
    report["termination_status"] = string(stop)
    report["primal_status"] = string(primal_status(m))
    # A continuous problem may have no MIP gap.
    gap = try
        relative_gap(m)
    catch err
        err isa InterruptException && rethrow()
        NaN
    end
    if isfinite(gap) && gap >= 0
        report["relative_gap"] = gap
    end
    return report
end

# Include REopt's original diagnostics, even if only one solve returned an
# error report. MicrogridUP recognizes the paired failure text on retry.
function failed_cases(reason, reports...)
    failure = REopt.handle_errors()
    errors = failure["Messages"]["errors"]
    for raw in reports
        raw isa AbstractDict || continue
        for error in get(get(raw, "Messages", Dict()), "errors", [])
            error in errors || push!(errors, error)
        end
    end
    push!(errors, ("REoptSolver", [reason]))
    return failure
end

# Use the same case order and aggregation as REopt.run_reopt(models, inputs),
# but check the two primals before it discards either model or the BAU status.
function solve_cases(baseline, design, inputs)
    inputs isa AbstractDict && return inputs  # Input construction error.
    try
        if inputs.s.settings.off_grid_flag
            # Off-grid REopt uses only the first model and has no baseline.
            raw = run_reopt((baseline, inputs))
            result = case_result(baseline, inputs, raw)
            isnothing(result) && return failed_cases("REopt returned no usable off-grid solution.", raw)
        else
            bau = REopt.BAUInputs(inputs)
            cases = ((baseline, bau), (design, inputs))
            raw = Vector{Any}(undef, 2)
            Threads.@threads for i in eachindex(cases)
                raw[i] = run_reopt(cases[i])
            end
            before = case_result(baseline, bau, raw[1])
            after = case_result(design, inputs, raw[2])
            if isnothing(before) || isnothing(after)
                # A timeout without an incumbent should not trigger an outage-window retry.
                for (model, name) in ((design, "proposed design"), (baseline, "existing system"))
                    if termination_status(model) == MOI.TIME_LIMIT &&
                            (result_count(model) == 0 || primal_status(model) != MOI.FEASIBLE_POINT)
                        return failed_cases("REopt reached the time limit without a feasible solution for the $name.", raw...)
                    end
                end
                return failed_cases("REopt scenarios solved either with errors or non-optimal solutions.", raw...)
            end
            result = REopt.combine_results(inputs, before, after, bau.s)
            result["Financial"] = merge(result["Financial"], REopt.proforma_results(inputs, result))
            for key in ("status", "termination_status", "primal_status", "relative_gap")
                haskey(before, key) && (result[key * "_bau"] = before[key])
            end
        end
        isempty(inputs.techs.pv) || REopt.organize_multiple_pv_results(inputs, result)
        return result
    catch error
        return isnothing(error) ? REopt.handle_errors() : REopt.handle_errors(error, stacktrace(catch_backtrace()))
    end
end
