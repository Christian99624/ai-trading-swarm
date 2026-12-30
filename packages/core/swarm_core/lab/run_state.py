"""Redis keys shared by the lab service (writes the status) and the gateway (asks for a run, shows the status)."""

STATUS = "lab:run:status"  # {"state": running | ok | error, "progress", "step", "started_at", ...}
REQUEST = "lab:run:request"  # set by the dashboard button, taken by the lab service
ALIVE = "lab:run:alive"  # heartbeat of the lab service
BUILDER_QUEUE = "lab:builder:queue"  # JSON {"id", "n_trials"} pushed by the gateway, taken by the lab service
PROP_REQUEST = "lab:prop:request"  # set by the dashboard: simulate the prop challenge (services.lab.prop_job)
PROP_STATUS = "lab:prop:status"  # {"state": running | ok | error, "progress", "step", "error", ...}
SEARCH_REQUEST = "lab:search:request"  # set by the dashboard: search for strategies now, not only at night
SEARCH_STATUS = "lab:search:status"  # the current or last slice of the night search (services.lab.search_job)
HISTORY_STATUS = "lab:history:status"  # last update of the funding and liquidation history (services.lab.history_job)
BUILDER_STATUS = "lab:builder:status:"  # + id: {"state": queued | running | ok | error, "progress", "step", ...}
