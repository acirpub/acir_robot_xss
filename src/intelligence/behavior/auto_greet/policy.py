"""Visit boundaries depend on fresh observations, never track ID changes."""


class VisitPolicy:
    def __init__(self):
        self.last_person = {}
        self.salutation = ""
        self.last_trigger = float("-inf")
        self.handled = False
        self.last_sequence = None
        self.last_seen_frame = None
        self.reset_evidence()

    def reset_evidence(self):
        self.candidate = self.empty = self.ready = None
        self._track = None
        self.first_target = self.identified = None
        self._person = ""
        self.reason = ""
        self.state = "WAITING_DATA"

    def observe(self, observation, now, config, block, resolve=None):
        p, rules = config.presence, config.policy
        stamp = observation.monotonic_time
        if not 0 <= now - stamp <= p.max_observation_age_seconds:
            return False
        if self.last_seen_frame is not None:
            gap = stamp - self.last_seen_frame
            if gap > p.max_observation_age_seconds:
                # Do not requeue a confirmed visit that was waiting for quiet
                # or cooldown when the camera dropped out.
                if self.ready is not None:
                    self.handled = True
                self.reset_evidence()
            elif gap <= 0 or observation.frame_sequence <= self.last_sequence:
                return False
        self.last_seen_frame, self.last_sequence = stamp, observation.frame_sequence
        cooling = now - self.last_trigger < rules.cooldown_seconds
        face = observation.target
        if face is None:
            self._track = self.first_target = self.identified = None
            self._person = ""
            self.candidate = self.ready = None
            if self.empty is None:
                self.empty = stamp
            if stamp - self.empty >= p.disappear_seconds:
                self.handled = False
            self.state = "PRESENT" if self.handled else ("COOLDOWN" if cooling else "IDLE")
            return False
        self.empty = None
        if self.handled and (rules.once_per_visit or cooling):
            self.state = "PRESENT"
            return False

        # Record arrival on the behavior's monotonic clock. Recognition may
        # precede entry into the greeting area. Never reuse another track's time.
        if self._track != face.track_id:
            self._track, self.first_target = face.track_id, stamp
            self._person, self.identified = "", None
            self.candidate = self.ready = None
        person = face.person_id if config.identity.enabled else ""
        if person != self._person:
            self._person = person
            self.identified = stamp if person else None

        d = config.detection
        if not (face.confirmed and face.image_width > 0 and face.image_height > 0
                and d.min_confidence <= face.confidence <= 1
                and d.min_face_width_ratio <= face.bbox[2] / face.image_width <= 1
                and d.center_x_min <= face.center_normalized[0] <= d.center_x_max):
            self.candidate = self.ready = None
            self.state, self.reason = "IDLE", "outside_greeting_area"
            return False

        if self.candidate is None:
            self.candidate, self.ready = stamp, None
        if block == "user_speaking":
            self.handled = True
            self.state, self.reason = "PRESENT", block
            self.candidate = self.ready = None
            return False
        if stamp - self.candidate < p.appear_seconds:
            self.state, self.reason = "CANDIDATE", ""
            return False
        identity = config.identity
        if self.ready is None:
            self.ready = stamp
        was_waiting = self.state == "WAITING_IDENTITY"
        if (identity.enabled and face.identity_pending and not face.person_id
                and not cooling and not block and
                stamp - self.ready < min(identity.wait_seconds, rules.max_wait_seconds)):
            self.state, self.reason = "WAITING_IDENTITY", ""
            return False
        if cooling or block or (not was_waiting and stamp - self.ready > rules.max_wait_seconds):
            self.state = "COOLDOWN" if cooling else "READY"
            self.reason = "cooldown" if cooling else (block or "expired")
            if stamp - self.ready >= rules.max_wait_seconds:
                self.state, self.handled = "PRESENT", True
                self.candidate = self.ready = None
            return False

        self.salutation = ""
        if identity.enabled:
            key = face.person_id
            if key and resolve:
                self.salutation = resolve(key)
            if not self.salutation and not identity.greet_unknown:
                self.state, self.reason, self.handled = "PRESENT", "unknown_person", True
                self.candidate = self.ready = None
                return False
            if self.salutation:
                if now - self.last_person.get(key, float("-inf")) < identity.person_cooldown_seconds:
                    self.state, self.reason, self.handled = "PRESENT", "person_cooldown", True
                    self.candidate = self.ready = None
                    return False
                self.last_person[key] = now
        self.last_entry = self.candidate
        self.last_ready = self.ready
        self.last_trigger, self.handled = now, True
        self.candidate = self.ready = None
        self.state, self.reason = "PRESENT", ""
        return True
