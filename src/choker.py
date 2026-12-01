import threading
import random

class Choker:
    def __init__(self, cfg, logger, stop_event, handlers, state_lock, own_bitfield):
        # k = preferred neighbors, p = unchoking interval, m = optimistically unchoking interval
        self.k = cfg.num_preferred_neighbors 
        self.p = cfg.unchoking_interval
        self.m = cfg.optimistic_unchoking_interval
        self.logger = logger
        self.stop_event = stop_event
        self.handlers = handlers # peer list shared by all threads of single peer process
        self.state_lock = state_lock # lock shared by each handler
        self.own_bitfield = own_bitfield

        #init choker managed fields
        self.preferred_neighbors = set()
        self.optimistic_neighbor = None

        self.choke_lock = threading.Lock()

        # background threads that will pick peers
        self.preferred_neighbor_thread = None
        self.optimistic_neighbor_thread = None

    def join(self, timeout=None):
        if self.preferred_neighbor_thread is not None:
            self.preferred_neighbor_thread.join(timeout)
        if self.optimistic_neighbor_thread is not None:
            self.optimistic_neighbor_thread.join(timeout)

    # used by thread to pick preferred neighbor every p seconds
    def preferred_neighbors_loop(self):
        while not self.stop_event.is_set():
            try:
                self.pick_preferred_neighbor()
            except Exception as e:
                print(f"error in preferred loop: {e}")
            self.stop_event.wait(self.p)

    # used by thread to pick optimitic neighbor every m seconds
    def optimistic_neighbor_loop(self):
        while not self.stop_event.is_set():
            try:
                self.pick_optimistic_neighbor()
            except Exception as e:
                print(f"error in optimistic loop: {e}")
            self.stop_event.wait(self.m)

    # start two threads that pick optimistic and preferred neighbors every p/m seconds
    def start(self):
        self.preferred_neighbor_thread = threading.Thread(target=self.preferred_neighbors_loop)
        self.preferred_neighbor_thread.daemon = True # allow program to close without thread closing
        self.preferred_neighbor_thread.start()

        # repeat for thread that will pick optimistic neighbor
        self.optimistic_neighbor_thread = threading.Thread(target=self.optimistic_neighbor_loop)
        self.optimistic_neighbor_thread.daemon = True
        self.optimistic_neighbor_thread.start()

    #filter the peer handlers list and return the active peers
    def get_live_handlers(self):
        h = []
        for handler in self.handlers:
            if handler.running and handler.target_peer_id != -1:
                h.append(handler)
        return h
    
    def pick_preferred_neighbor(self):
        # use choke lock to not pick optimistic and prefered at same time
        with self.choke_lock: 
            # state lock to get frozen list of handlers
            with self.state_lock:
                h = self.get_live_handlers()
                # get rate of each peer handler
                rates = {}
                for handler in h:
                    rates[handler]  = handler.bytes_downloaded
                    #reset rate for next interval
                    handler.bytes_downloaded = 0
                interested_peers = [handler for handler in h if handler.has_interest]
                # check if we already have the whole file
                is_complete = self.own_bitfield.is_complete()

            # Put peers in random order
            random.shuffle(interested_peers)

            if not is_complete:
                # sorting after shuffle will provide random tiebreaks
                interested_peers.sort(key=lambda h: rates[h], reverse=True)

            # pick k preferred neighbors
            preferred = {h.target_peer_id for h in interested_peers[:self.k]}
            # choke if not preferred or optimistic
            for handler in h:
                should_choke = True
                if handler.target_peer_id in preferred or handler.target_peer_id == self.optimistic_neighbor:
                    should_choke = False
                handler.set_choke(should_choke)
            # update preferred and log change
            if preferred != self.preferred_neighbors:
                self.preferred_neighbors = preferred
                self.logger.log_changed_preferred_neighbors(sorted(preferred))
           

    def pick_optimistic_neighbor(self):
        # use choke lock to not pick optimistic and prefered at same time
        with self.choke_lock: 
            # state lock to get frozen list of handlers
            with self.state_lock:
                h = self.get_live_handlers()
                optimistic_candidates = []
                # check peers for optimistic neighbor candidates
                for handler in h:
                    if (not handler.has_interest or not handler.is_choking
                    or handler.target_peer_id in self.preferred_neighbors):
                        continue
                    optimistic_candidates.append(handler)
                # get the current optimistic peer handler
                prev_optimistic = None
                for handler in h:
                    if handler.target_peer_id == self.optimistic_neighbor:
                        prev_optimistic = handler
                        break
            if prev_optimistic == None:
                self.optimistic_neighbor = None
            # if no candidates keep current optimistic neighbor
            if not optimistic_candidates:
                return
                    
            #pick new random optimistic neighbor from candidates
            new = random.choice(optimistic_candidates)
            # if previously optimistic not preferred, choke it
            if prev_optimistic is not None and prev_optimistic.target_peer_id not in self.preferred_neighbors:
                prev_optimistic.set_choke(True)
            new.set_choke(False)
            #update and log change
            self.optimistic_neighbor = new.target_peer_id
            self.logger.log_changed_optimistically_unchoked_neighbor(new.target_peer_id)
