# Same-host speech timing for matching ReSpeaker samples. Never use ASR completion as capture time.
AsrResult result
# Pairs of [start, end] in monotonic seconds. Empty if capture was discontinuous.
float64[] intervals
