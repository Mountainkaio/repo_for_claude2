import hashlib
import os
import base64
import uuid
from flask import Flask, render_template, send_from_directory, request
from flask_socketio import SocketIO, emit
from werkzeug.utils import secure_filename
from delta import Delta
import json as json

app = Flask(__name__)
app.config['SECRET_KEY'] = 'sua_chave_secreta_aqui'
app.config['MAX_CONTENT_LENGTH'] = 16 * 1024 * 1024
socketio = SocketIO(app, cors_allowed_origins="*")

USER_ID_SALT = os.environ.get('USER_ID_SALT', 'fallback_salt_change_this_for_prod')
ROLES_FILE = 'users.json'
BANNED_IPS_FILE = 'banned_ips.json'
DEFAULT_ROLE = "guest"

documents = {}
users = {}
active_users = {}

if not os.path.exists("documents"):
    os.makedirs("documents")
if not os.path.exists("images"):
    os.makedirs("images")

ALLOWED_EXTENSIONS = {'png', 'jpg', 'jpeg', 'gif', 'bmp', 'webp'}

def generate_user_id(ip_address):
    hash_input = f"{ip_address}:{USER_ID_SALT}".encode('utf-8')
    return hashlib.sha256(hash_input).hexdigest()

def load_roles():

    global roles_data
    try:
        if os.path.exists(ROLES_FILE):
            with open(ROLES_FILE, 'r', encoding='utf-8') as f:
                roles_data = json.load(f)
        else:
            roles_data = {"default_role": DEFAULT_ROLE}
            save_roles()
        print(f"Roles loaded from {ROLES_FILE}")
    except Exception as e:
        print(f"Error loading roles: {e}")
        roles_data = {"default_role": DEFAULT_ROLE}

def save_roles():
    try:
        with open(ROLES_FILE, 'w', encoding='utf-8') as f:
            json.dump(roles_data, f, indent=2, ensure_ascii=False)
    except Exception as e:
        print(f"Error saving roles: {e}")

def load_banned_ips():
    global banned_ips
    try:
        if os.path.exists(BANNED_IPS_FILE):
            with open(BANNED_IPS_FILE, 'r', encoding='utf-8') as f:
                banned_ips = set(json.load(f))
        else:
            banned_ips = set()
            save_banned_ips()
        print(f"Banned IPs loaded from {BANNED_IPS_FILE}")
    except Exception as e:
        print(f"Error loading banned IPs: {e}")
        banned_ips = set()

def save_banned_ips():
    try:
        with open(BANNED_IPS_FILE, 'w', encoding='utf-8') as f:
            json.dump(list(banned_ips), f, indent=2)
    except Exception as e:
        print(f"Error saving banned IPs: {e}")

def get_user_role(user_id):
    # Check if the user_id is associated with the hardcoded 'Jan' user
    # This check relies on the 'default_username' being stored when 'Jan' logs in.
    stored_username = roles_data.get(user_id, {}).get("default_username")
    if stored_username == "Jan":
        return "admin"

    # Normal role lookup
    return roles_data.get(user_id, {}).get("role", roles_data.get("default_role", DEFAULT_ROLE))
# --- END MODIFIED get_user_role function ---

def set_user_role(user_id, role, default_username=None):
    if user_id not in roles_data:
        roles_data[user_id] = {}
    roles_data[user_id]["role"] = role
    if default_username:
        roles_data[user_id]["default_username"] = default_username
    save_roles()

def ban_ip(ip_address):
    banned_ips.add(ip_address)
    save_banned_ips()

def unban_ip(ip_address):
    banned_ips.discard(ip_address)
    save_banned_ips()

def is_ip_banned(ip_address):
    return ip_address in banned_ips

def load_documents():
    global documents
    documents = {}
    if os.path.exists("documents"):
        for filename in os.listdir("documents"):
            if filename.endswith(".txt"):
                try:
                    file_path = os.path.join("documents", filename)
                    if os.path.getsize(file_path) == 0:
                        documents[filename] = Delta()
                    else:
                        with open(file_path, "r", encoding="utf-8") as f:
                            content_str = f.read()
                            ops_list = json.loads(content_str)
                            documents[filename] = Delta(ops_list)
                except json.JSONDecodeError as je:
                    print(f"Erro ao decodificar JSON do arquivo {filename}: {je}. Inicializando como Delta vazio.")
                    documents[filename] = Delta()
                except Exception as e:
                    print(f"Erro ao carregar {filename}: {e}")
                    documents[filename] = Delta()

def save_document(filename, delta_content):
    try:
        if hasattr(delta_content, 'ops'):
            ops_to_save = delta_content.ops
        else:
            ops_to_save = delta_content

        content_str = json.dumps(ops_to_save, ensure_ascii=False, separators=(',', ':'))
        with open(os.path.join("documents", filename), "w", encoding="utf-8") as f:
            f.write(content_str)
    except Exception as e:
        print(f"Erro ao salvar {filename}: {e}")

def delete_document(filename):
    try:
        file_path = os.path.join("documents", filename)
        if os.path.exists(file_path):
            os.remove(file_path)
            return True
        return False
    except Exception as e:
        print(f"Erro ao deletar {filename}: {e}")
        return False

def rename_document(old_filename, new_filename):
    try:
        old_path = os.path.join("documents", old_filename)
        new_path = os.path.join("documents", new_filename)
        if os.path.exists(old_path) and not os.path.exists(new_path):
            os.rename(old_path, new_path)
            return True
        return False
    except Exception as e:
        print(f"Erro ao renomear {old_filename} para {new_filename}: {e}")
        return False

def allowed_file(filename):
    return '.' in filename and \
           filename.rsplit('.', 1)[1].lower() in ALLOWED_EXTENSIONS

def send_user_list():
    user_list = {}
    for sid, user_info in active_users.items():
        user_list[sid] = {
            "username": user_info["username"],
            "current_file": user_info["current_file"]
        }
    socketio.emit('user_list_update', {"users": user_list})

@app.route('/')
def index():
    return render_template('index.html')

@app.route('/<path:filename>')
def static_files(filename):
    return send_from_directory('.', filename)

@app.route('/images/<filename>')
def uploaded_file(filename):
    return send_from_directory('images', filename)

@socketio.on('connect')
def handle_connect():
    ip_address = request.environ.get('REMOTE_ADDR')
    print(f"Cliente conectando: {request.sid} (IP: {ip_address})")

    if is_ip_banned(ip_address):
        print(f"Conexão rejeitada para IP banido: {ip_address}")
        emit('connection_error', {'message': 'Seu IP foi banido deste servidor.'})
        return

@socketio.on('set_username')
def handle_set_username(data):
    try:
        username = data.get('username', '').strip()
        if not username:
            emit('connection_error', {'message': 'Nome de usuário é obrigatório'})
            return
        if len(username) < 2:
            emit('connection_error', {'message': 'O nome de usuário deve ter pelo menos 2 caracteres'})
            return
        ip_address = request.environ.get('REMOTE_ADDR')
        user_id = generate_user_id(ip_address)
        if is_ip_banned(ip_address):
             print(f"Tentativa de login por IP banido: {ip_address}")
             emit('connection_error', {'message': 'Seu IP foi banido deste servidor.'})
             return

        # --- HARDCODE ROLE FOR 'Jan' ---
        # Determine the role for this session.
        # Check if the username attempting to log in is 'Jan'.
        if username == "Jan":
            # If the username is 'Jan', explicitly assign and store the 'admin' role.
            user_role = "admin"
            # Ensure this assignment is persisted in the roles_data file.
            # This makes 'Jan' an admin permanently associated with this user_id/IP.
            set_user_role(user_id, "admin", default_username=username)
            print(f"Hardcoded 'admin' role for user 'Jan' (ID: {user_id[:10]}...)")
        else:
            # For all other users, get the role normally (from storage or default).
            user_role = get_user_role(user_id)
            # Ensure non-'Jan' users also have their username stored if they are new
            # or if their entry somehow lacks the default_username.
            # This is important for the get_user_role check above to work if they reconnect.
            if user_id not in roles_data or "default_username" not in roles_data[user_id]:
                 # set_user_role also handles saving roles_data
                 set_user_role(user_id, user_role, default_username=username)
        # --- END HARDCODE ---

        # Store user info in session dictionaries
        users[request.sid] = username
        active_users[request.sid] = {
            "username": username,
            "current_file": None,
            "user_id": user_id,
            "ip_address": ip_address,
            "role": user_role # Use the determined role (could be hardcoded 'admin')
        }

        # Logging for user recognition/registration
        # This part is simplified as the role setting logic is mostly above.
        if user_id in roles_data and "role" in roles_data[user_id]:
             # User was already known (either loaded or just set for 'Jan')
             print(f"Usuário reconhecido: ID {user_id[:10]}..., IP {ip_address}, Nome {username}, Papel {user_role}")
        else:
             # This case should be rare now, mostly for non-'Jan' users on first login
             # if the set_user_role logic above didn't trigger (e.g., data corruption).
             # The logic above should cover setting the role for new non-'Jan' users too.
             # Keeping a basic log structure.
             print(f"Novo usuário registrado: ID {user_id[:10]}..., IP {ip_address}, Nome {username}, Papel {user_role}")


        print(f"Usuário {username} ({request.sid}) entrou")
        # Emit success, ensuring the correct role ('admin' for 'Jan') is sent
        emit('connection_success', {'username': username, 'role': user_role})
        emit('document_list', {'documents': list(documents.keys())})
        send_user_list()
    except Exception as e:
        print(f"Erro ao definir username: {e}")
        emit('connection_error', {'message': 'Erro interno do servidor'})


@socketio.on('disconnect')
def handle_disconnect():
    try:
        if request.sid in users:
            username = users[request.sid]
            if request.sid in active_users:
                del active_users[request.sid]
            del users[request.sid]
            print(f"Usuário {username} ({request.sid}) saiu")
            send_user_list()
        else:
            print(f"Cliente {request.sid} desconectado")
    except Exception as e:
        print(f"Erro na desconexão: {e}")

def check_permission(sid, required_roles):
    user_role = active_users.get(sid, {}).get("role", DEFAULT_ROLE)
    return user_role in required_roles

@socketio.on('open_document')
def handle_open_document(data):
    try:
        if request.sid not in users:
            emit('error', {'message': 'Você precisa definir um nome de usuário primeiro'})
            return

        filename = data.get('filename', '').strip()
        if not filename:
            emit('error', {'message': 'Nome do arquivo é obrigatório'})
            return
        if not filename.endswith('.txt'):
            filename += '.txt'
        if filename not in documents:
            if not check_permission(request.sid, ["vip", "admin", "owner"]):
                emit('error', {'message': 'Permissão insuficiente para criar novos arquivos.'})
                return
            documents[filename] = Delta()
            save_document(filename, documents[filename])
            socketio.emit('document_list', {'documents': list(documents.keys())})
        if request.sid in active_users:
            active_users[request.sid]["current_file"] = filename
            send_user_list()
        emit('document_content_delta', {
            'filename': filename,
            'delta': documents[filename].ops
        })
    except Exception as e:
        print(f"Erro ao abrir documento: {e}")
        emit('error', {'message': 'Erro ao abrir documento'})

@socketio.on('edit')
def handle_edit(data):
    try:
        if request.sid not in users:
            emit('error', {'message': 'Você precisa definir um nome de usuário primeiro'})
            return

        if not check_permission(request.sid, ["vip", "admin", "owner"]):
            emit('error', {'message': 'Permissão insuficiente para editar documentos.'})
            return

        filename = data.get('filename', '')
        delta_ops = data.get('delta')
        username = users[request.sid]
        if not filename or delta_ops is None:
            emit('error', {'message': 'Nome do arquivo e delta são obrigatórios'})
            return
        if filename not in documents:
             documents[filename] = Delta()

        try:
            incoming_delta = Delta(delta_ops)
        except Exception as e:
             print(f"Erro ao criar Delta a partir das operações: {e}")
             emit('error', {'message': 'Formato de delta inválido'})
             return

        documents[filename] = documents[filename].compose(incoming_delta)

        save_document(filename, documents[filename])

        socketio.emit('update_delta', {
            'filename': filename,
            'delta': incoming_delta.ops,
            'sender': request.sid,
            'username': username
        }, include_self=False)

    except Exception as e:
        print(f"Erro ao editar documento: {e}")
        emit('error', {'message': 'Erro ao salvar documento'})

@socketio.on('delete_document')
def handle_delete_document(data):
    try:
        if request.sid not in users:
            emit('error', {'message': 'Você precisa definir um nome de usuário primeiro'})
            return

        if not check_permission(request.sid, ["admin", "owner"]):
            emit('error', {'message': 'Permissão insuficiente para deletar documentos.'})
            return

        filename = data.get('filename', '').strip()
        if not filename:
            emit('error', {'message': 'Nome do arquivo é obrigatório'})
            return
        if not filename.endswith('.txt'):
            filename += '.txt'
        if filename not in documents:
            emit('error', {'message': 'Arquivo não encontrado'})
            return
        if delete_document(filename):
            del documents[filename]
            for sid, user_info in active_users.items():
                if user_info["current_file"] == filename:
                    active_users[sid]["current_file"] = None
            socketio.emit('document_list', {'documents': list(documents.keys())})
            send_user_list()
            socketio.emit('document_deleted', {
                'filename': filename,
                'message': f'O arquivo "{filename}" foi deletado por {users[request.sid]}'
            })
            emit('delete_success', {'message': f'Arquivo "{filename}" deletado com sucesso'})
        else:
            emit('error', {'message': 'Erro ao deletar o arquivo'})
    except Exception as e:
        print(f"Erro ao deletar documento: {e}")
        emit('error', {'message': 'Erro ao deletar documento'})

@socketio.on('rename_document')
def handle_rename_document(data):
    try:
        if request.sid not in users:
            emit('error', {'message': 'Você precisa definir um nome de usuário primeiro'})
            return

        if not check_permission(request.sid, ["admin", "owner"]):
            emit('error', {'message': 'Permissão insuficiente para renomear documentos.'})
            return

        old_filename = data.get('old_filename', '').strip()
        new_filename = data.get('new_filename', '').strip()
        if not old_filename or not new_filename:
            emit('error', {'message': 'Nomes de arquivo antigo e novo são obrigatórios'})
            return
        if not old_filename.endswith('.txt'):
            old_filename += '.txt'
        if not new_filename.endswith('.txt'):
            new_filename += '.txt'
        if old_filename not in documents:
            emit('error', {'message': 'Arquivo original não encontrado'})
            return
        if new_filename in documents:
            emit('error', {'message': 'Já existe um arquivo com esse nome'})
            return
        if rename_document(old_filename, new_filename):
            content = documents[old_filename]
            del documents[old_filename]
            documents[new_filename] = content
            for sid, user_info in active_users.items():
                if user_info["current_file"] == old_filename:
                    active_users[sid]["current_file"] = new_filename
            socketio.emit('document_list', {'documents': list(documents.keys())})
            send_user_list()
            socketio.emit('document_renamed', {
                'old_filename': old_filename,
                'new_filename': new_filename,
                'message': f'O arquivo "{old_filename}" foi renomeado para "{new_filename}" por {users[request.sid]}'
            })
            emit('rename_success', {
                'old_filename': old_filename,
                'new_filename': new_filename,
                'message': f'Arquivo renomeado de "{old_filename}" para "{new_filename}"'
            })
        else:
            emit('error', {'message': 'Erro ao renomear o arquivo'})
    except Exception as e:
        print(f"Erro ao renomear documento: {e}")
        emit('error', {'message': 'Erro ao renomear documento'})

@socketio.on('upload_image')
def handle_upload_image(data):
    try:
        if request.sid not in users:
            emit('upload_error', {'message': 'Você precisa definir um nome de usuário primeiro'})
            return

        if not check_permission(request.sid, ["vip", "admin", "owner"]):
            emit('upload_error', {'message': 'Permissão insuficiente para fazer upload de imagens.'})
            return

        image_data = data.get('image')
        filename = data.get('filename')
        if not image_data or not filename:
            emit('upload_error', {'message': 'Dados da imagem inválidos'})
            return
        header, encoded = image_data.split(',', 1)
        image_data = base64.b64decode(encoded)
        unique_filename = f"{uuid.uuid4().hex}_{secure_filename(filename)}"
        image_path = os.path.join("images", unique_filename)
        with open(image_path, "wb") as f:
            f.write(image_data)
        image_url = f"/images/{unique_filename}"
        emit('image_uploaded', {'url': image_url})
    except Exception as e:
        print(f"Erro ao fazer upload da imagem: {e}")
        emit('upload_error', {'message': 'Erro ao fazer upload da imagem'})

@socketio.on('change_username')
def handle_change_username(data):
    try:
        if request.sid not in users:
            print(f"Change username attempt failed: User {request.sid} not authenticated.")
            emit('username_change_error', {'message': 'Você precisa estar logado para alterar o nome.'})
            return
        new_username = data.get('new_username', '').strip()
        old_username = users.get(request.sid, '')
        if not new_username:
            emit('username_change_error', {'message': 'Novo nome de usuário é obrigatório.'})
            return
        if len(new_username) < 2:
            emit('username_change_error', {'message': 'O nome de usuário deve ter pelo menos 2 caracteres.'})
            return
        if new_username == old_username:
             emit('username_change_error', {'message': 'O novo nome deve ser diferente do atual.'})
             return
        for sid, username in users.items():
            if sid != request.sid and username == new_username:
                print(f"Change username attempt failed: '{new_username}' already taken by {sid}.")
                emit('username_change_error', {'message': 'Este nome de usuário já está em uso.'})
                return
        users[request.sid] = new_username
        if request.sid in active_users:
            active_users[request.sid]["username"] = new_username
        print(f"Usuário {old_username} ({request.sid}) alterou o nome para {new_username}")
        send_user_list()
        emit('username_changed', {
            'success': True,
            'old_username': old_username,
            'new_username': new_username,
            'message': f'Seu nome de usuário foi alterado de @{old_username} para @{new_username}'
        })
    except Exception as e:
        print(f"Erro interno do servidor ao alterar username para {request.sid}: {e}")
        emit('username_change_error', {'message': 'Erro interno do servidor ao alterar o nome.'})

@socketio.on('ban_user_ip')
def handle_ban_user_ip(data):
    try:
        if request.sid not in active_users:
            emit('error', {'message': 'Você precisa estar logado.'})
            return

        user_role = active_users[request.sid].get("role", DEFAULT_ROLE)
        if user_role != "owner":
            emit('error', {'message': 'Apenas o dono pode banir usuários.'})
            return

        target_sid = data.get('target_sid')
        if not target_sid or target_sid not in active_users:
            emit('error', {'message': 'Usuário alvo não encontrado.'})
            return

        target_ip = active_users[target_sid].get("ip_address")
        if not target_ip:
            emit('error', {'message': 'Não foi possível obter o IP do usuário alvo.'})
            return

        ban_ip(target_ip)
        print(f"IP {target_ip} banido pelo usuário {active_users[request.sid]['username']} ({request.sid})")

        emit('ban_success', {'message': f'IP {target_ip} banido com sucesso.'})

    except Exception as e:
        print(f"Erro ao banir usuário: {e}")
        emit('error', {'message': 'Erro ao banir usuário.'})

@socketio.on('unban_user_ip')
def handle_unban_user_ip(data):
    try:
        if request.sid not in active_users:
            emit('error', {'message': 'Você precisa estar logado.'})
            return

        user_role = active_users[request.sid].get("role", DEFAULT_ROLE)
        if user_role != "owner":
            emit('error', {'message': 'Apenas o dono pode desbanir usuários.'})
            return

        target_ip = data.get('target_ip')
        if not target_ip:
            emit('error', {'message': 'IP alvo não fornecido.'})
            return

        if not is_ip_banned(target_ip):
            emit('error', {'message': 'Este IP não está banido.'})
            return

        unban_ip(target_ip)
        print(f"IP {target_ip} desbanido pelo usuário {active_users[request.sid]['username']} ({request.sid})")

        emit('unban_success', {'message': f'IP {target_ip} desbanido com sucesso.'})

    except Exception as e:
        print(f"Erro ao desbanir usuário: {e}")
        emit('error', {'message': 'Erro ao desbanir usuário.'})

@socketio.on('get_banned_ips')
def handle_get_banned_ips():
    try:
        if request.sid not in active_users:
            emit('error', {'message': 'Você precisa estar logado.'})
            return

        user_role = active_users[request.sid].get("role", DEFAULT_ROLE)
        if user_role != "owner":
            emit('error', {'message': 'Apenas o dono pode ver a lista de IPs banidos.'})
            return
        emit('banned_ips_list', {'banned_ips': list(banned_ips)})

    except Exception as e:
        print(f"Erro ao obter lista de IPs banidos: {e}")
        emit('error', {'message': 'Erro ao obter lista de IPs banidos.'})

load_documents()
load_roles()
load_banned_ips()

if __name__ == '__main__':
    print("Servidor iniciado em http://localhost:5000")
    socketio.run(app, host='0.0.0.0', port=5000, debug=True, allow_unsafe_werkzeug=True)
