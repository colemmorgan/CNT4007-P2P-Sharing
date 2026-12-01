# Peer state, threading, messaging.

import threading
from message import MessageType, int_from_4_bytes, int_to_4_bytes
from bitfield import Bitfield
import random

class PeerHandler(threading.Thread):
    def __init__(self, target_peer_id, connection, own_bitfield, logger, own_id, file_manager = None, state_lock=None, all_handlers=None, peer_bitfields=None, stop_event=None):
        super().__init__()
        self.target_peer_id = target_peer_id
        self.connection = connection
        self.own_bitfield = own_bitfield
        self.logger = logger
        self.own_id = own_id
        self.file_manager = file_manager
        self.state_lock = state_lock if state_lock is not None else threading.Lock()
        self.all_handlers = all_handlers if all_handlers is not None else []
        self.peer_bitfields = peer_bitfields if peer_bitfields is not None else {}
        self.stop_event = stop_event if stop_event is not None else threading.Event()

        # initialize neighbor bitfield to none until its received from peer
        self.neighbor_bitfield = None
        self.running = True
        self.peer_choking_me = True
        self.pending_piece = None
        # does peer have interest
        self.has_interest = False
        self.is_choking = True
        # bytes downloaded since last peer pick
        self.bytes_downloaded = 0

    def run(self):
        try:
            #send handshake and wait for handshake response
            self.connection.send_handshake(self.own_id)

            received_id = self.connection.receive_handshake()

            # if got incoming connection, we dont know their id, and if outgoing, then check that its the right one
            if self.target_peer_id == -1:
                self.target_peer_id = received_id
            elif self.target_peer_id != received_id:
                print(f"Failed handshake, IDs do not match: expected")
                self.running = False
                return


            #send bitfield if there are pieces
            if not self.own_bitfield.is_empty():
                bitfield_payload = self.own_bitfield.piece_mask_as_bytes()
                self.connection.send_data(MessageType.BITFIELD, bitfield_payload)
            #main loop for listening
            while self.running and (self.stop_event is None or not self.stop_event.is_set()):
                message_type, payload = self.connection.receive_data()
                self.handle_message(message_type, payload)

        #any errors or closes stops the running
        except Exception as e:
            print(f"Error: {e}")
            self.running = False
        finally:
            self.connection.close()
    def send_have(self, piece_index):
        payload = int_to_4_bytes(piece_index)
        self.connection.send_data(MessageType.HAVE, payload)
    def request_next_piece(self):
        if self.peer_choking_me or self.neighbor_bitfield is None:
            return
        if self.pending_piece is not None:
            return
        with self.state_lock:
            missing_pieces = self.own_bitfield.missing_pieces(self.neighbor_bitfield)   

        if len(missing_pieces) > 0:
            chosen = random.choice(missing_pieces)
            self.pending_piece = chosen
            self.connection.send_data(MessageType.REQUEST, int_to_4_bytes(chosen))
    def handle_message(self, message_type, payload):
        
        #initial messages parsing
        if message_type == MessageType.BITFIELD:
            #parse and check interest
            bitfield = Bitfield.bitfield_from_bytes(payload, self.own_bitfield.num_pieces)
            with self.state_lock:
                self.neighbor_bitfield = bitfield
                if self.peer_bitfields is not None and self.target_peer_id is not None:
                    self.peer_bitfields[self.target_peer_id] = bitfield
        
            self.check_interest()


        elif message_type == MessageType.HAVE:
            # parse piece index and update neighbor bitfield then check interest
            piece_index = int_from_4_bytes(payload)
            with self.state_lock:
                if self.neighbor_bitfield is None:
                    self.neighbor_bitfield = Bitfield(self.own_bitfield.num_pieces)
                self.neighbor_bitfield.set_has_piece(piece_index)
                if self.peer_bitfields is not None and self.target_peer_id is not None:
                    self.peer_bitfields[self.target_peer_id] = self.neighbor_bitfield
           

            self.logger.log_received_have(self.target_peer_id, piece_index)
            self.check_interest()

        elif message_type == MessageType.CHOKE:
            self.peer_choking_me = True
            self.pending_piece = None
            self.logger.log_choked(self.target_peer_id)
        elif message_type == MessageType.UNCHOKE:
            self.peer_choking_me = False
            self.logger.log_unchoked(self.target_peer_id)
            self.request_next_piece()
        elif message_type == MessageType.REQUEST:
            # dont send any pieces while choking
            if self.is_choking:
                return
            piece_index = int_from_4_bytes(payload)
            if self.file_manager is not None:
                with self.state_lock:
                    has_it = self.own_bitfield.has_piece(piece_index)
                if has_it:
                    piece_data = self.file_manager.read_piece(piece_index)
                    piece_payload = int_to_4_bytes(piece_index) + piece_data
                    self.connection.send_data(MessageType.PIECE, piece_payload)
        elif message_type == MessageType.PIECE:
            piece_index = int_from_4_bytes(payload[:4])
            piece_data = payload[4:]

            # write the piece to file and update bitfield
            if self.file_manager is not None:
                self.file_manager.write_piece(piece_index, piece_data)

            with self.state_lock:
                self.own_bitfield.set_has_piece(piece_index)
                self.bytes_downloaded += len(piece_data)
                current_count = self.own_bitfield.count()
                total_pieces = self.own_bitfield.num_pieces

            self.pending_piece = None
            self.logger.log_downloaded_piece(self.target_peer_id, piece_index, current_count)
            if current_count == total_pieces:
                self.logger.log_download_complete()

            for handler in self.all_handlers:
                if handler is not self and handler.running:
                    try:
                        handler.send_have(piece_index)
                    except Exception as e:
                        pass

            if not self.peer_choking_me:
                self.request_next_piece()

        elif message_type == MessageType.INTERESTED:
            self.logger.log_received_interested(self.target_peer_id)
            self.has_interest = True
        elif message_type == MessageType.NOT_INTERESTED:
            self.logger.log_received_not_interested(self.target_peer_id)
            self.has_interest = False

    def check_interest(self):

        # cant check interest if we dont have neighbors bitfield
        if self.neighbor_bitfield is None:
            return
        with self.state_lock:
            missing_pieces = self.own_bitfield.missing_pieces(self.neighbor_bitfield)

        # if theres pieces needed, then interested, otherwise not interested
        if len(missing_pieces) > 0:
            self.connection.send_data(MessageType.INTERESTED)
        else:
            self.connection.send_data(MessageType.NOT_INTERESTED)

    # set chocking state and message peer update
    def set_choke(self, choke: bool):
        if choke == self.is_choking:
            return
        self.is_choking = choke
        try:
            # send choke msg
            self.connection.send_data(MessageType.CHOKE if choke else MessageType.UNCHOKE)
        except Exception:
            self.running = False
        