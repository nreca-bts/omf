# Run a single OMF request. Paths and user data arrive as JSON, never Julia source.
import JSON
import PowerModelsONM as ONM
import PowerModelsDistribution as PMD

request = JSON.parsefile(ARGS[1])
action = request["action"]
if action == "settings"
    settings = ONM.build_settings_new(
        request["network"];
        raw_settings=request["custom"],
        switch_close_actions_ub=request["max_switch_actions"],
        vm_lb_pu=request["vm_lb_pu"],
        vm_ub_pu=request["vm_ub_pu"],
        vad_deg=request["vad_deg"],
        line_limit_multiplier=something(request["line_limit_mult"], Inf),
    )
    ONM.write_json(request["output"], settings; indent=2)
elseif action == "events"
    ONM.build_events_file(
        request["network"], request["output"];
        custom_events=Dict{String,Any}[request["custom"]...],
        default_switch_state=request["state"],
        default_switch_dispatchable=request["dispatchable"],
        default_switch_status=request["status"],
    )
elseif action == "solve"
    args = request["args"]
    # Keep the original file paths in ONM's runtime report. Translate legacy
    # settings first, then apply OMF's solver options without editing the file.
    args["raw_args"] = copy(args)
    settings = ONM.parse_settings(args["settings"])
    args["settings"] = ONM.recursive_merge(settings, request["overrides"])
    ONM.entrypoint(args)
else
    error("Unknown PowerModelsONM action")
end
