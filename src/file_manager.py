import os
import threading

class FileManager:
    def __init__(self, own_id, file_name, file_size, piece_size, num_pieces, has_file, source_path = None):
        self.own_id = own_id
        self.file_name = file_name
        self.file_size = file_size
        self.piece_size = piece_size
        self.num_pieces = num_pieces
        self.has_file = has_file
        self.lock = threading.Lock()
        self.pieces = {}

        self.peer_dir = f"peer_{self.own_id}"
        os.makedirs(self.peer_dir, exist_ok=True)
        self.output_path = os.path.join(self.peer_dir, self.file_name)

        if self.has_file:
            path_to_read = source_path if source_path else self.output_path
            self._load_existing_file(path_to_read)

    def _load_existing_file(self, path):
        with open(path, 'rb') as f:
            for i in range(self.num_pieces):
                piece_data = f.read(self.piece_size)
                if not piece_data:
                    break
                self.pieces[i] = piece_data
    def read_piece(self, piece_index):
        with self.lock:
            if piece_index in self.pieces:
                return self.pieces[piece_index]
            else:
                raise ValueError(f"Piece {piece_index} not available.")

    def write_piece(self, piece_index, data):
        with self.lock:
            if piece_index not in self.pieces:
                self.pieces[piece_index] = data
            if len(self.pieces) == self.num_pieces:
                self._assemble_file()

    def _assemble_file(self):
        with open(self.output_path, 'wb') as f:
            for i in range(self.num_pieces):
                piece = self.pieces.get(i)
                if piece is not None:
                    f.write(piece)
