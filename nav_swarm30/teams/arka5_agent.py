import math

def dist(ax, ay, bx, by):
    return math.hypot(ax - bx, ay - by)

NEG_INF = -1e12


class Agent:
    def __init__(self, agent_id, world_bounds, speed, seed):
        self.id = agent_id
        self.speed = speed

        # Capability
        self.capabilities = None
        self.cap_initialized = False

        # CBBA-lite
        self.current_task = None
        self.winning_bids = {}

        # Communication control
        self.last_broadcast = -999
        self.broadcast_interval = 0.8

        # Leader (only needed for S6)
        self.is_leader = (agent_id == 0)
        self.term = 0
        self.last_leader_seen = 0.0

    # ------------------------------------------------------------
    # CAPABILITY HANDLING (CRITICAL)
    # ------------------------------------------------------------
    def init_capabilities(self, self_state, tasks):
        if self.cap_initialized:
            return

        # Simulator-provided (BEST)
        if "capabilities" in self_state:
            self.capabilities = set(self_state["capabilities"])
            self.cap_initialized = True
            return

        if "caps" in self_state:
            self.capabilities = set(self_state["caps"])
            self.cap_initialized = True
            return

        # Infer S7 from tasks
        caps_in_tasks = sorted({
            t["cap"] for t in tasks
            if "cap" in t and t["cap"] is not None
        })

        if not caps_in_tasks:
            self.capabilities = None  # universal
            self.cap_initialized = True
            return

        # Deterministic, fixed mapping (NO ROTATION)
        cap_list = caps_in_tasks
        self.capabilities = {cap_list[self.id % len(cap_list)]}
        self.cap_initialized = True

    def can_do(self, task):
        if "cap" not in task or task["cap"] is None:
            return True
        if self.capabilities is None:
            return True
        return task["cap"] in self.capabilities

    # ------------------------------------------------------------
    # BID FUNCTION (CLEAN + STRONG)
    # ------------------------------------------------------------
    def bid(self, task, t, x, y):
        if not self.can_do(task):
            return NEG_INF

        d = dist(x, y, task["x"], task["y"])
        travel_time = d / self.speed
        slack = task["deadline"] - t - travel_time

        if slack <= 0:
            return NEG_INF

        value_density = task["value"] / (d + 1.0)
        urgency = 1.0 + 6.0 / (slack + 1.0)

        cap_bonus = 5.0 if ("cap" in task and task["cap"] is not None) else 1.0

        return value_density * urgency * cap_bonus

    # ------------------------------------------------------------
    # TASK SELECTION (THE WINNER)
    # ------------------------------------------------------------
    def select_task(self, t, self_state, tasks):
        x, y = self_state["x"], self_state["y"]

        # Separate capability tasks
        cap_tasks = [
            tsk for tsk in tasks
            if ("cap" in tsk and tsk["cap"] is not None)
        ]

        # HARD PRIORITY: capability tasks only
        candidates = cap_tasks if cap_tasks else tasks

        best = None
        best_bid = NEG_INF

        for task in candidates:
            b = self.bid(task, t, x, y)
            if b > best_bid:
                best_bid = b
                best = task

        return best

    # ------------------------------------------------------------
    # NAVIGATION
    # ------------------------------------------------------------
    def navigate(self, self_state, task):
        if task is None:
            return 0.0, 0.0

        dx = task["x"] - self_state["x"]
        dy = task["y"] - self_state["y"]
        d = math.hypot(dx, dy)

        if d < 0.5:
            return 0.0, 0.0

        return (dx / d) * self.speed, (dy / d) * self.speed

    # ------------------------------------------------------------
    # COMMUNICATION (MINIMAL)
    # ------------------------------------------------------------
    def prepare_messages(self, t, task):
        outbox = []

        if task and (t - self.last_broadcast) > self.broadcast_interval:
            outbox.append({
                "type": "bundle",
                "agent": self.id,
                "bundle": [(task["id"], 1.0)]
            })
            self.last_broadcast = t

        if self.is_leader and (t - self.last_leader_seen) > 1.0:
            outbox.append({
                "type": "leader_heartbeat",
                "leader": self.id,
                "term": self.term
            })
            self.last_leader_seen = t

        return outbox

    # ------------------------------------------------------------
    # MAIN LOOP
    # ------------------------------------------------------------
    def step(self, t, dt, self_state, tasks_visible, inbox):
        self_state["current_time"] = t

        if not self.cap_initialized and tasks_visible:
            self.init_capabilities(self_state, tasks_visible)

        # Task selection
        task = self.select_task(t, self_state, tasks_visible)
        self.current_task = task["id"] if task else None

        # Motion
        vx, vy = self.navigate(self_state, task)

        # Messages
        outbox = self.prepare_messages(t, task)

        return {"vx": vx, "vy": vy}, outbox
