import sys
import threading
from bitfield import Bitfield
from config import create_common_cfg, create_peer_info
from file_manager import FileManager
from logger import Logger
from p2p_connection import Listener, create_p2p_connection
from peer import PeerHandler
from choker import Choker


def accept_incoming_connections(listener, own_id, own_bitfield, logger, file_manager, state_lock, all_handlers, stop_event):
    listener._server.settimeout(1.0) 
    while not stop_event.is_set():
        try:
            connection = listener.accept()
            handler = PeerHandler(-1, connection, own_bitfield, logger, own_id, file_manager, state_lock, all_handlers)
            with state_lock:
                all_handlers.append(handler)
            handler.start()
        except TimeoutError:
            continue
        except OSError:
            break
        except Exception as e:
                    continue

def main() -> None:
    if len(sys.argv) < 2:
        print("Usage: python peerProcess.py <peer_id>")
        return

    own_id = int(sys.argv[1])
    common_cfg = create_common_cfg()
    peer_info_list = create_peer_info()

    own_info = None
    priority_peers = []
    for peer_info in peer_info_list:
        if peer_info.peer_id == own_id:
            own_info = peer_info
            break
        priority_peers.append(peer_info)
    if own_info is None:
        print(f"Peer ID {own_id} not found in PeerInfo.cfg")
        return
    logger = Logger(own_id)
    own_bitfield = Bitfield(common_cfg.num_pieces, own_info.has_file)
    file_manager = FileManager(own_id, common_cfg.file_name, common_cfg.file_size, common_cfg.piece_size, common_cfg.num_pieces, own_info.has_file)
    state_lock = threading.Lock()
    handlers = []
    stop_event = threading.Event()

    listener = Listener(own_info.listening_port)
    accept_thread = threading.Thread(target=accept_incoming_connections, args=(listener, own_id, own_bitfield, logger, file_manager, state_lock, handlers, stop_event))
    accept_thread.start()

    for peer_info in priority_peers:
        connection = create_p2p_connection(peer_info.host_name, peer_info.listening_port)
        logger.log_made_connection(peer_info.peer_id)
        handler = PeerHandler(peer_info.peer_id, connection, own_bitfield, logger, own_id, file_manager, state_lock, handlers)
        with state_lock:
            handlers.append(handler)
        handler.start()

    choker = Choker(cfg=common_cfg, logger=logger, stop_event=stop_event, handlers=handlers, state_lock=state_lock, own_bitfield=own_bitfield)
    choker.start()

    try:
        for handler in handlers:
            handler.join()
    except KeyboardInterrupt:
        pass
    finally:
        stop_event.set()
        choker.join(timeout=2)
        listener.close()
        for handler in handlers:
            handler.running = False
            handler.connection.close()
        for handler in handlers:
            handler.join()


if __name__ == "__main__":
    main()