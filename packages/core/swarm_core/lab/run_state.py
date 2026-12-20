"""Redis keys shared by the lab service (writes the status) and the gateway (asks for a run, shows the status)."""

STATUS = "lab:run:status"  # {"state": running | ok | error, "progress", "step", "started_at", ...}
REQUEST = "lab:run:request"  # set by the dashboard button, taken by the lab service
ALIVE = "lab:run:alive"  # heartbeat of the lab service
BUILDER_QUEUE = "lab:builder:queue"  # JSON {"id", "n_trials"} pushed by the gateway, taken by the lab service
BUILDER_STATUS = "lab:builder:status:"  # + id: {"state": queued | running | ok | error, "progress", "step", ...}
