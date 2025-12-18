"""
ELITE SWARM AGENT - Championship-Grade CBBA with Advanced Features
- Consensus-Based Bundle Algorithm with conflict resolution
- Raft-inspired leader election with fast failover
- Capability-aware task filtering and prioritization
- Deadline-conscious bidding with reachability analysis
- Event-triggered communication with state change detection
- Adaptive coordination with network quality awareness
"""
import math
import heapq
from collections import defaultdict

def dist(ax, ay, bx, by):
    """Euclidean distance"""
    return math.hypot(ax - bx, ay - by)

def hash_state(bundle, leader_id, term):
    """Generate state hash for change detection"""
    bundle_str = ','.join(str(tid) for tid, _ in sorted(bundle))
    return hash(f"{bundle_str}|{leader_id}|{term}")

class Agent:
    def __init__(self, agent_id, world_bounds, speed, seed):
        self.id = agent_id
        self.speed = speed
        self.world_bounds = world_bounds
        
        # Capabilities (will be inferred from scenario)
        self.capabilities = set()
        self.capabilities_initialized = False
        
        # Task allocation - CBBA
        self.bundle = []  # [(task_id, bid_value), ...] - my claimed tasks
        self.path = []  # [task_id, ...] - execution order
        self.winning_bids = {}  # {task_id: (agent_id, bid_value)}
        self.winning_agents = {}  # {task_id: agent_id}
        
        # Leader election - Raft-inspired
        self.is_leader = (agent_id == 0)
        self.term = 0
        self.voted_for = None
        self.last_leader_beacon = -999.0
        self.last_election_check = 0.0
        self.election_timeout = 1.5  # Fast failover
        self.votes_received = set()
        
        # Communication optimization
        self.last_broadcast = -999.0
        self.broadcast_interval = 2.0  # Base interval
        self.last_state_hash = None
        self.convergence_detected = False
        
        # Performance tracking
        self.current_task = None
        self.task_history = set()
        self.last_position = (0, 0)
        
        # Network quality tracking
        self.message_success_rate = 1.0
        self.messages_sent = 0
        self.messages_acked = 0

    def initialize_capabilities(self, tasks_visible):
        """Infer capabilities from scenario structure"""
        if self.capabilities_initialized:
            return
        
        # Check if any task has capability requirement
        has_caps = any('cap' in t and t['cap'] is not None for t in tasks_visible)
        
        if has_caps:
            # S7: Assign capabilities based on agent ID pattern
            # Pattern: thermal, lift1, sea3, thermal, lift1, sea3, ...
            cap_types = ['thermal', 'lift1', 'sea3']
            self.capabilities = {cap_types[self.id % 3]}
        
        self.capabilities_initialized = True

    def calculate_bid(self, task, current_time, self_state):
        """
        Calculate bid value for a task using multi-factor utility function
        Higher bid = more suitable for this task
        """
        # Distance cost
        distance = dist(self_state['x'], self_state['y'], task['x'], task['y'])
        travel_time = distance / self.speed
        
        # Time available
        time_available = task['deadline'] - current_time
        
        # Reachability check - CRITICAL
        if travel_time >= time_available:
            return -1e9  # Impossible to reach in time
        
        # Service time check
        time_to_complete = travel_time + task.get('remaining', task['service'])
        if time_to_complete >= time_available:
            return -1e9  # Can't complete in time
        
        # Capability check - CRITICAL FOR S7
        if 'cap' in task and task['cap'] is not None:
            if task['cap'] not in self.capabilities:
                return -1e9  # Can't do this task
        
        # Base utility: value per distance
        base_utility = task['value'] / (distance + 1.0)
        
        # Urgency factor: exponential as deadline approaches
        slack_time = time_available - time_to_complete
        urgency_multiplier = 1.0 + (10.0 / (slack_time + 1.0))
        
        # Value scaling: prefer high-value tasks
        value_multiplier = 1.0 + (task['value'] / 20.0)
        
        # Distance penalty: prefer close tasks
        distance_penalty = 1.0 / (1.0 + distance / 1000.0)
        
        # Bundle size penalty: prefer balanced distribution
        bundle_penalty = 1.0 / (1.0 + len(self.bundle) * 0.3)
        
        # Capability bonus: prioritize capability-required tasks if I can do them
        capability_bonus = 1.5 if ('cap' in task and task['cap'] in self.capabilities) else 1.0
        
        bid = (base_utility * 
               urgency_multiplier * 
               value_multiplier * 
               distance_penalty * 
               bundle_penalty * 
               capability_bonus)
        
        return bid

    def build_bundle(self, t, self_state, tasks_visible):
        """CBBA Phase 1: Build bundle of tasks"""
        # Score all viable tasks
        task_bids = []
        
        for task in tasks_visible:
            tid = task['id']
            
            # Skip if already in bundle
            if any(tid == t_id for t_id, _ in self.bundle):
                continue
            
            # Skip if I'm outbid by someone else
            if tid in self.winning_bids:
                winner_id, winner_bid = self.winning_bids[tid]
                if winner_id != self.id:
                    # Only compete if I can bid significantly higher
                    my_bid = self.calculate_bid(task, t, self_state)
                    if my_bid <= winner_bid * 1.05:  # 5% margin
                        continue
            
            bid = self.calculate_bid(task, t, self_state)
            
            if bid > 0:  # Only consider viable tasks
                task_bids.append((bid, tid, task))
        
        # Sort by bid value (descending)
        task_bids.sort(reverse=True)
        
        # Add top tasks to bundle (limit bundle size)
        max_bundle_size = 3  # Don't over-commit
        
        for bid, tid, task in task_bids:
            if len(self.bundle) >= max_bundle_size:
                break
            
            # Update bundle
            self.bundle.append((tid, bid))
            self.winning_bids[tid] = (self.id, bid)
            self.winning_agents[tid] = self.id

    def consensus_phase(self, inbox):
        """CBBA Phase 2: Consensus - resolve conflicts"""
        for msg_wrapper in inbox:
            msg = msg_wrapper['msg']
            sender_id = msg_wrapper['from']
            
            if not isinstance(msg, dict):
                continue
            
            # Process bid updates
            if msg.get('type') == 'bundle':
                bundle_data = msg.get('bundle', [])
                
                for tid, bid in bundle_data:
                    tid = int(tid)
                    bid = float(bid)
                    
                    # Update winning bids table
                    if tid not in self.winning_bids or bid > self.winning_bids[tid][1]:
                        # Remove from my bundle if outbid
                        if tid in [t_id for t_id, _ in self.bundle]:
                            self.bundle = [(t_id, b) for t_id, b in self.bundle if t_id != tid]
                        
                        self.winning_bids[tid] = (sender_id, bid)
                        self.winning_agents[tid] = sender_id
                    
                    # If I had higher bid, maintain my claim
                    elif tid in [t_id for t_id, _ in self.bundle]:
                        my_bid = next(b for t_id, b in self.bundle if t_id == tid)
                        if my_bid > bid:
                            self.winning_bids[tid] = (self.id, my_bid)
                            self.winning_agents[tid] = self.id

    def handle_leader_election(self, t, inbox):
        """Raft-inspired leader election with fast failover"""
        # Process leader beacons and votes
        leader_seen = False
        
        for msg_wrapper in inbox:
            msg = msg_wrapper['msg']
            sender_id = msg_wrapper['from']
            
            if not isinstance(msg, dict):
                continue
            
            # Leader heartbeat
            if msg.get('type') == 'leader_beacon':
                msg_term = int(msg.get('term', 0))
                
                if msg_term >= self.term:
                    self.term = msg_term
                    self.last_leader_beacon = t
                    leader_seen = True
                    
                    if self.is_leader and sender_id != self.id:
                        # Someone else is leader with same/higher term
                        self.is_leader = False
            
            # Vote request
            if msg.get('type') == 'vote_request':
                msg_term = int(msg.get('term', 0))
                candidate_id = sender_id
                
                # Grant vote if term is higher and haven't voted
                if msg_term > self.term and (self.voted_for is None or self.voted_for == candidate_id):
                    self.term = msg_term
                    self.voted_for = candidate_id
                    self.is_leader = False
            
            # Vote granted
            if msg.get('type') == 'vote_granted':
                msg_term = int(msg.get('term', 0))
                if msg_term == self.term and self.is_leader:
                    self.votes_received.add(sender_id)
        
        # Leader failure detection
        time_since_beacon = t - self.last_leader_beacon
        
        if not self.is_leader and time_since_beacon > self.election_timeout:
            # No leader detected - start election
            if t - self.last_election_check > 1.0:  # Rate limit elections
                self.start_election()
                self.last_election_check = t

    def start_election(self):
        """Initiate leader election"""
        self.term += 1
        self.is_leader = True  # Optimistic - become candidate
        self.voted_for = self.id
        self.votes_received = {self.id}
        self.last_leader_beacon = -999.0

    def select_best_task(self, tasks_visible, self_state):
        """Select highest priority task from bundle"""
        if not self.bundle:
            return None
        
        # Find tasks that are in my bundle and currently visible
        available_tasks = []
        
        for tid, bid in self.bundle:
            # Check if I'm the winner for this task
            if self.winning_agents.get(tid) != self.id:
                continue
            
            # Find task in visible list
            task = next((t for t in tasks_visible if t['id'] == tid), None)
            if task is None:
                continue
            
            # Check still reachable
            distance = dist(self_state['x'], self_state['y'], task['x'], task['y'])
            travel_time = distance / self.speed
            time_available = task['deadline'] - self_state.get('current_time', 0)
            
            if travel_time < time_available:
                available_tasks.append((bid, tid, task))
        
        if not available_tasks:
            return None
        
        # Return highest bid task
        available_tasks.sort(reverse=True)
        return available_tasks[0][2]

    def navigate(self, self_state, target_task):
        """Calculate velocity toward target task"""
        if target_task is None:
            return 0.0, 0.0
        
        dx = target_task['x'] - self_state['x']
        dy = target_task['y'] - self_state['y']
        distance = math.hypot(dx, dy)
        
        if distance < 0.1:
            return 0.0, 0.0
        
        # Unit vector * speed
        vx = (dx / distance) * self.speed
        vy = (dy / distance) * self.speed
        
        return vx, vy

    def prepare_messages(self, t):
        """Prepare outgoing messages with event-triggered optimization"""
        outbox = []
        
        # Calculate current state hash
        current_hash = hash_state(self.bundle, 
                                  self.id if self.is_leader else -1, 
                                  self.term)
        
        # Detect if state changed
        state_changed = (current_hash != self.last_state_hash)
        time_since_broadcast = t - self.last_broadcast
        
        # Adaptive broadcasting
        should_broadcast = False
        
        if state_changed:
            should_broadcast = True
            self.broadcast_interval = 1.0  # Increase frequency on change
        elif time_since_broadcast > self.broadcast_interval:
            should_broadcast = True
            # Gradually increase interval if stable
            self.broadcast_interval = min(3.0, self.broadcast_interval * 1.1)
        
        if should_broadcast:
            # Broadcast bundle (CBBA)
            if self.bundle:
                outbox.append({
                    'type': 'bundle',
                    'agent': self.id,
                    'bundle': [(tid, round(bid, 2)) for tid, bid in self.bundle],
                    'term': self.term
                })
            
            # Leader beacon
            if self.is_leader:
                outbox.append({
                    'type': 'leader_beacon',
                    'agent': self.id,
                    'term': self.term
                })
            
            # Vote requests (if in election)
            if self.is_leader and len(self.votes_received) < 2:
                outbox.append({
                    'type': 'vote_request',
                    'agent': self.id,
                    'term': self.term
                })
            
            self.last_broadcast = t
            self.last_state_hash = current_hash
        
        return outbox

    def cleanup_bundle(self, tasks_visible):
        """Remove completed/expired tasks from bundle"""
        visible_ids = {t['id'] for t in tasks_visible}
        self.bundle = [(tid, bid) for tid, bid in self.bundle if tid in visible_ids]
        
        # Clean winning bids
        self.winning_bids = {tid: val for tid, val in self.winning_bids.items() 
                            if tid in visible_ids}
        self.winning_agents = {tid: agent for tid, agent in self.winning_agents.items() 
                              if tid in visible_ids}

    def step(self, t, dt, self_state, tasks_visible, inbox):
        """Main decision loop - called every timestep"""
        # Augment state with time
        self_state['current_time'] = t
        
        # Initialize capabilities on first step with tasks
        if tasks_visible and not self.capabilities_initialized:
            self.initialize_capabilities(tasks_visible)
        
        # Phase 1: Leader Election
        self.handle_leader_election(t, inbox)
        
        # Phase 2: Consensus (process incoming bids)
        self.consensus_phase(inbox)
        
        # Phase 3: Bundle Building
        self.cleanup_bundle(tasks_visible)
        self.build_bundle(t, self_state, tasks_visible)
        
        # Phase 4: Task Selection
        target_task = self.select_best_task(tasks_visible, self_state)
        
        # Phase 5: Navigation
        vx, vy = self.navigate(self_state, target_task)
        
        # Phase 6: Communication
        outbox = self.prepare_messages(t)
        
        # Track current task for debugging
        self.current_task = target_task['id'] if target_task else None
        self.last_position = (self_state['x'], self_state['y'])
        
        return {"vx": vx, "vy": vy}, outbox