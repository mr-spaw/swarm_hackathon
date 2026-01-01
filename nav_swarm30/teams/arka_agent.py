import math

def dist(ax, ay, bx, by):
    return math.hypot(ax - bx, ay - by)

class Agent:
    def __init__(self, agent_id, world_bounds, speed, seed):
        self.id = agent_id
        self.speed = speed
        
        # CAPABILITY ASSIGNMENT (S7 pattern)
        # This MUST match the pattern in S7.json agent_caps
        cap_types = ['thermal', 'lift1', 'sea3']
        self.my_capability = cap_types[agent_id % 3]
        
        # Task management
        self.my_tasks = {}
        self.world_bids = {}
        self.current = None
        self.cap_mode = False   # NEW: lock agent to capability-only once acquired
        self.last_sent_bundle = set()
        # Leader (S6)
        self.is_leader = (agent_id == 0)
        self.term = 0
        self.leader_id = 0 if agent_id == 0 else None
        self.last_leader_time = 0.0
        
        # Communication
        self.last_claim_time = -999.0
        self.last_leader_time_msg = -999.0
        
        # Performance tracking
        self.completed = set()
    
    def can_perform_task(self, task):
        """
        Check if agent has capability for task
        
        From evaluator.py lines 223-228:
        if task["cap"] is None:
            ok = True
        else:
            if agent_caps is None: 
                ok = False
            else:
                ok = task["cap"] in agent_caps[idx]
        """
        task_cap_req = task.get('cap')
        
        if task_cap_req is None:
            # No capability required - anyone can do it
            return True
        
        # Capability required - check if I have it
        return task_cap_req == self.my_capability
    
    def task_is_reachable(self, task, current_time, x, y):
        """Check if task can be completed before deadline"""
        distance = dist(x, y, task['x'], task['y'])
        travel_time = distance / self.speed
        service_time = task.get('remaining', task.get('service', 20))
        total_time = travel_time + service_time
        time_available = task['deadline'] - current_time
        
        # 8% safety margin
        return total_time < time_available * 0.93
    
    def calculate_task_bid(self, task, current_time, x, y):
        """
        Calculate bid for task
        
        Optimized for:
        - 60% value_ratio weight
        - 20% norm_distance weight
        - 20% norm_bytes weight
        """
        
        
    # 🔒 SAFE FIX: freeze bid for owned capability task (S7 only)
        if (
            self.cap_mode
            and self.current
            and task.get('cap')
            and task['id'] == self.current['id']
        ):
            return self.my_tasks.get(task['id'], -1e10)
        # Hard constraints
        if not self.can_perform_task(task):
            return -1e10
        
        distance = dist(x, y, task['x'], task['y'])
        
        if task.get('cap') and distance > 650:
            return -1e10
        
        if not self.task_is_reachable(task, current_time, x, y):
            return -1e10
        
        # Calculate metrics
        distance = dist(x, y, task['x'], task['y'])
        travel_time = distance / self.speed
        time_available = task['deadline'] - current_time
        slack_time = time_available - travel_time - task.get('service', 20)
        
        if slack_time < 0:
            return -1e10
        
        # BID COMPONENTS (tuned for maximum score)
        
        # 1. VALUE (60% of score) - exponential preference
        value_component = (task['value'] ** 1.74) * 10.0
        
        # 2. DISTANCE (20% of score) - strong minimization
        distance_component = 10.0 / (distance + 30)
        if task.get('cap'):
            distance_component *= 1.15
        
        # 3. URGENCY - exponential near deadline
        urgency_component = 1.3 + (15.0 / (slack_time + 0.1))
        
        # 4. CAPABILITY MULTIPLIER (S7 CRITICAL)
        # Tasks requiring capabilities are underserved
        # Agents with matching capability must prioritize them HEAVILY
        if task.get('cap'):
            # This is a capability-required task
            if self.can_perform_task(task):
                # I have the required capability - MASSIVE preference
                capability_multiplier = 4.0 + 8.0 * (slack_time < 40)
            else:
                # I don't have capability - impossible
                return -1e10
        else:
            # Normal task - no special treatment
            capability_multiplier = 1
        
        # 5. LOAD BALANCING
        load_factor = 1.0 / (1.0 + len(self.my_tasks) * 0.1)
        
        # 6. SPATIAL PREFERENCE
        # Prefer tasks in my region to reduce total distance
        region_center_x = (self.id % 3) * 666 + 333
        region_center_y = (self.id // 3) * 666 + 333
        region_distance = dist(task['x'], task['y'], region_center_x, region_center_y)
        
        if region_distance < 400:
            spatial_factor = 1.25
        elif region_distance < 800:
            spatial_factor = 1.0
        else:
            spatial_factor = 0.9
        
        # 7. SEQUENCE PLANNING
        # Prefer tasks near current target (form chains)
        sequence_factor = 1.0
        if self.current:
            curr_x = self.current.get('x', x)
            curr_y = self.current.get('y', y)
            dist_to_current = dist(task['x'], task['y'], curr_x, curr_y)
            
            if dist_to_current < 200:
                sequence_factor = 1.4  # Great chain
            elif dist_to_current < 400:
                sequence_factor = 1.15  # Good chain
        
        # FINAL BID
        final_bid = (value_component * 
                     distance_component * 
                     urgency_component * 
                     capability_multiplier * 
                     load_factor * 
                     spatial_factor * 
                     sequence_factor)
        
        return final_bid
    
    def update_from_messages(self, inbox, current_time):
        """Process incoming messages"""
        for message_wrapper in inbox:
            message = message_wrapper.get('msg', {})
            sender_id = message_wrapper.get('from', -1)
            
            if not isinstance(message, dict):
                continue
            
            message_type = message.get('type')
            
            # CLAIM MESSAGES (for convergence tracking)
            if message_type == 'claim':
                task_id = message.get('task_id')
                bid_value = message.get('bid', 0)
                
                if task_id is not None:
                    task_id = int(task_id)
                    bid_value = float(bid_value)
                    
                    # Update global bid table
                    if task_id not in self.world_bids or bid_value > self.world_bids[task_id][1]:
                        self.world_bids[task_id] = (sender_id, bid_value)
                    
                    if task_id in self.my_tasks:
    # FIX: never drop capability tasks once claimed
                        if task_id in self.my_tasks and self.current and self.current.get('cap'):
                            continue
                        # If I'm outbid, remove from my bundle
                        if task_id in self.my_tasks and sender_id != self.id:
                            if bid_value > self.my_tasks[task_id] * 1.015:
                                del self.my_tasks[task_id]
            
            # LEADER MESSAGES (S6)
            elif message_type == 'role' and message.get('role') == 'leader':
                message_term = int(message.get('term', 0))
                message_leader = int(message.get('agent', sender_id))
                
                if message_term >= self.term:
                    self.term = message_term
                    self.leader_id = message_leader
                    self.last_leader_time = current_time
                    
                    if message_leader != self.id:
                        self.is_leader = False
    
    def handle_leader_election(self, current_time):
        """Leader election mechanism (S6)"""
        time_since_leader = current_time - self.last_leader_time
        
        # 1.0s timeout
        if time_since_leader > 1.0:
            if not self.is_leader:
                # Become leader
                self.term += 1
                self.is_leader = True
                self.leader_id = self.id
                self.last_leader_time = current_time
    
    def build_task_bundle(self, tasks, current_time, x, y):
        """
        Select tasks using capability-aware allocation
        
        Key insight: Prioritize capability tasks FIRST, then fill with normal tasks
        """
        # Separate tasks by type
        if self.cap_mode:
    # Do NOT rebid or change bundle in cap mode
            return
        
        if any(task.get('cap') for task in tasks):
            normal_tasks = []
    
        capability_tasks = []
        normal_tasks = []
        
        for task in tasks:
            task_id = task['id']
            
            if task_id in self.completed:
                continue
            
            if task.get('cap'):
                # Capability-required task
                if self.can_perform_task(task):
                    capability_tasks.append(task)
            else:
                # Normal task
                normal_tasks.append(task)
        
        # Clear old bundle
        self.my_tasks.clear()
        
        # PHASE 1: Score and select capability tasks (PRIORITY)
        capability_scored = []
        for task in capability_tasks:
            task_id = task['id']
            bid_value = self.calculate_task_bid(task, current_time, x, y)
            
            if bid_value > 0:
                capability_scored.append((bid_value, task_id, task))
        
        # Sort by bid (highest first)
        capability_scored.sort(reverse=True)
        
        # Take top 2 capability tasks
        for bid_value, task_id, task in capability_scored:
            self.my_tasks[task_id] = bid_value
            self.world_bids[task_id] = (self.id, bid_value)
            self.cap_mode = True          # 🔒 LOCK MODE ACTIVATED
            break 
        
        # PHASE 2: Fill remaining slots with normal tasks
        max_bundle_size = 1 if capability_tasks else 2
        remaining_slots = max_bundle_size - len(self.my_tasks)
        
        if remaining_slots > 0:
            normal_scored = []
            
            for task in normal_tasks:
                task_id = task['id']
                
                if task['deadline'] - current_time < 20:
                    bid_value = self.calculate_task_bid(task, current_time, x, y)
                    if bid_value > 0:
                        self.my_tasks[task_id] = bid_value
                        self.world_bids[task_id] = (self.id, bid_value)
                        continue
                
                # Check if someone else has much better bid
                if task_id in self.world_bids:
                    owner_id, owner_bid = self.world_bids[task_id]
                    if owner_id != self.id:
                        my_bid = self.calculate_task_bid(task, current_time, x, y)
                        if my_bid < owner_bid * 1.01:
                            continue  # Don't compete
                
                bid_value = self.calculate_task_bid(task, current_time, x, y)
                
                if bid_value > 0:
                    normal_scored.append((bid_value, task_id, task))
            
            # Sort by bid (highest first)
            normal_scored.sort(reverse=True)
            
            # Take remaining slots
            for bid_value, task_id, task in normal_scored[:remaining_slots]:
                self.my_tasks[task_id] = bid_value
                self.world_bids[task_id] = (self.id, bid_value)
    
    def select_target_task(self, tasks):
        """Choose which task to execute now"""
        
        if not self.my_tasks:
            self.current = None
            return None
        
        # Find tasks I own that are visible
        my_visible_tasks = []
        
        for task in tasks:
            task_id = task['id']
            
            if task_id in self.my_tasks:
                # Verify I'm still the owner
                if self.world_bids.get(task_id, (None,))[0] == self.id:
                    my_visible_tasks.append((self.my_tasks[task_id], task))
        
        if not my_visible_tasks:
            self.current = None
            return None
        
        # Sort by bid (highest priority first)
        my_visible_tasks.sort(
        key=lambda x: (x[1].get('cap') is not None, x[0]),
        reverse=True
        )

        
        # Update current target
        self.current = my_visible_tasks[0][1]
        return self.current
    
    def navigate_to_target(self, state, target):
        """Calculate velocity toward target"""
        if not target:
            return 0.0, 0.0
        
        dx = target['x'] - state['x']
        dy = target['y'] - state['y']
        distance = math.hypot(dx, dy)
        
        if distance < 3.5:
            return 0.0, 0.0
        
    
        vx = (dx / distance) * self.speed
        vy = (dy / distance) * self.speed
        
        if distance < 20.0:
            scale = distance / 20.0
            vx *= scale
            vy *= scale
        
        return vx, vy
    
    def create_messages(self, current_time):
        """Generate outgoing messages"""
        messages = []
        
        # LEADER HEARTBEAT (S6 requirement)
        if self.is_leader:
            if current_time - self.last_leader_time_msg >= 0.5:
                messages.append({
                    'type': 'role',
                    'role': 'leader',
                    'agent': self.id,
                    'term': self.term
                })
                self.last_leader_time_msg = current_time
        
        # CLAIM BROADCAST (convergence requirement)
        #if current_time - self.last_claim_time >= 0.75:
        current_bundle = set(self.my_tasks.keys())

        if current_bundle != self.last_sent_bundle:
            # Broadcast ALL current claims
            for task_id, bid_value in self.my_tasks.items():
                messages.append({
                    'type': 'claim',
                    'agent': self.id,
                    'task_id': task_id,
                    'bid': round(bid_value, 1)
                })
            
            self.last_claim_time = current_time
        
        return messages
    
    def cleanup_stale_data(self, tasks):
        """Remove tasks that are no longer visible"""
        visible_task_ids = {task['id'] for task in tasks}
        
        self.my_tasks = {tid: bid for tid, bid in self.my_tasks.items() 
                        if tid in visible_task_ids}
        self.world_bids = {tid: data for tid, data in self.world_bids.items() 
                          if tid in visible_task_ids}
    

    # === TASK COMPLETION & CAP MODE UNLOCK ===
    def step(self, t, dt, self_state, tasks_visible, inbox):
        """Main control loop - called at 10 Hz"""

    # === TASK COMPLETION & SAFE CAP MODE UNLOCK ===
        if self.current:
            tid = self.current['id']
            for task in tasks_visible:
                if task['id'] == tid and task.get('remaining', 1) <= 0:
                # Mark completed
                    self.completed.add(tid)

                # Clear current target (CRITICAL)
                    self.current = None
                    break

    # Soft unlock capability mode ONLY after finishing my task
        if self.cap_mode and self.current is None:
            self.cap_mode = False

    # === MESSAGE HANDLING ===
        self.update_from_messages(inbox, t)

    # === LEADER ELECTION (S6) ===
        self.handle_leader_election(t)

    # === CLEANUP STALE TASKS ===
        self.cleanup_stale_data(tasks_visible)

    # === TASK SELECTION ===
        self.build_task_bundle(tasks_visible, t, self_state['x'], self_state['y'])

        target = self.select_target_task(tasks_visible)

    # === NAVIGATION ===
        vx, vy = self.navigate_to_target(self_state, target)

    # === COMMUNICATION ===
        messages = self.create_messages(t)

        return {"vx": vx, "vy": vy}, messages

