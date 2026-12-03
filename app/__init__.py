
from flask import Flask, jsonify, request
from flask_cors import CORS
from dotenv import load_dotenv
from datetime import datetime, timedelta, timezone
import os
from sqlalchemy import inspect, text
from werkzeug.middleware.proxy_fix import ProxyFix
from app.extensions import db, jwt, limiter

load_dotenv()


ATIVIDADE_INTERVALO_GRAVACAO = timedelta(seconds=60)


def create_app(test_config=None):
    app = Flask(__name__)

    api_jwt_key = (
        (test_config or {}).get("JWT_SECRET_KEY")
        or os.getenv("JWT_SECRET_KEY")
    )

    if not api_jwt_key:
        raise RuntimeError(
            "JWT_SECRET_KEY não foi configurada no ambiente."
        )
    chave_de_exemplo = api_jwt_key.strip().lower() in {
        "change-me",
        "change-me-in-production",
        "your-secret-key",
        "your-secret-key-here",
        "secret",
        "placeholder",
        "test-secret",
        "test-key-long-enough-for-hmac-sha256",
    }
    if len(api_jwt_key) < 32 or (
        chave_de_exemplo and not (test_config or {}).get("TESTING")
    ):
        raise RuntimeError(
            "JWT_SECRET_KEY deve ter pelo menos 32 caracteres e não pode "
            "usar um valor de exemplo."
        )

    # Configurações básicas
    app.config["SQLALCHEMY_DATABASE_URI"] = os.getenv(
        "DATABASE_URL",
        "sqlite:///banco_dados.db",
    )
    app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False

    # Configurações JWT
    app.config["JWT_SECRET_KEY"] = api_jwt_key
    app.config["JWT_ACCESS_TOKEN_EXPIRES"] = timedelta(hours=8)
    app.config["MAX_CONTENT_LENGTH"] = 256 * 1024
    app.config["JWT_TOKEN_LOCATION"] = ["headers"]
    app.config["RATELIMIT_STORAGE_URI"] = os.getenv(
        "RATELIMIT_STORAGE_URI",
        "memory://",
    )
    app.config["RATELIMIT_HEADERS_ENABLED"] = True
    app.config["RATELIMIT_ENABLED"] = not bool(
        (test_config or {}).get("TESTING")
    )
    app.config["PERSONAL_THEME_STUDENT_IDS"] = os.getenv(
        "PERSONAL_THEME_STUDENT_IDS",
        "",
    )

    if test_config:
        app.config.update(test_config)

    # Atrás de proxy reverso (PythonAnywhere etc.) o IP real vem de
    # X-Forwarded-For. Defina TRUSTED_PROXIES com o número de proxies
    # confiáveis; 0 (padrão) ignora o header e evita falsificação de IP.
    try:
        proxies_confiaveis = int(os.getenv("TRUSTED_PROXIES", "0"))
    except ValueError as erro:
        raise RuntimeError("TRUSTED_PROXIES deve ser um inteiro.") from erro
    if proxies_confiaveis > 0:
        app.wsgi_app = ProxyFix(
            app.wsgi_app,
            x_for=proxies_confiaveis,
            x_proto=proxies_confiaveis,
            x_host=proxies_confiaveis,
        )

    try:
        personal_theme_student_ids = frozenset(
            int(item.strip())
            for item in str(app.config["PERSONAL_THEME_STUDENT_IDS"]).split(",")
            if item.strip()
        )
    except ValueError as erro:
        raise RuntimeError(
            "PERSONAL_THEME_STUDENT_IDS deve conter IDs inteiros separados por vírgula."
        ) from erro
    if any(student_id <= 0 for student_id in personal_theme_student_ids):
        raise RuntimeError("PERSONAL_THEME_STUDENT_IDS deve conter IDs positivos.")
    app.config["PERSONAL_THEME_STUDENT_IDS"] = personal_theme_student_ids

    frontend_origins = [
        origin.strip()
        for origin in os.getenv(
            "FRONTEND_ORIGINS",
            (
                "http://localhost:5173,"
                "http://127.0.0.1:5173,"
                "https://simu-oab.vercel.app"
            ),
        ).split(",")
        if origin.strip()
    ]
    CORS(
        app,
        resources={r"/api/*": {"origins": frontend_origins}},
        expose_headers=[
            "X-Total-Count",
            "X-Page",
            "X-Per-Page",
            "X-Total-Pages",
            "Idempotent-Replayed",
        ],
    )

    # Inicializa as extensões
    db.init_app(app)
    jwt.init_app(app)
    limiter.init_app(app)

    # Registra as rotas
    from app.routes.auth import auth_bp
    from app.routes.admin import admin_bp
    from app.routes.simulados import simulados_bp
    from app.routes.revisao import revisao_bp
    from app.routes.suporte import suporte_bp
    from app.routes.apoio import apoio_bp
    from app.routes.apoiadores import apoiadores_bp
    from app.routes.emails_admin import emails_admin_bp
    from app.routes.privacidade import privacidade_bp
    from app.routes.comunicados import comunicados_bp
    from app.routes.cargos import cargos_bp
    from app.routes.novidades import novidades_bp

    app.register_blueprint(auth_bp)
    app.register_blueprint(admin_bp)
    app.register_blueprint(simulados_bp)
    app.register_blueprint(revisao_bp)
    app.register_blueprint(suporte_bp)
    app.register_blueprint(apoio_bp)
    app.register_blueprint(apoiadores_bp)
    app.register_blueprint(emails_admin_bp)
    app.register_blueprint(privacidade_bp)
    app.register_blueprint(comunicados_bp)
    app.register_blueprint(cargos_bp)
    app.register_blueprint(novidades_bp)

    @app.after_request
    def adicionar_headers_de_seguranca(resposta):
        resposta.headers.setdefault("X-Content-Type-Options", "nosniff")
        resposta.headers.setdefault("X-Frame-Options", "DENY")
        resposta.headers.setdefault(
            "Referrer-Policy",
            "strict-origin-when-cross-origin",
        )
        resposta.headers.setdefault(
            "Permissions-Policy",
            "camera=(), microphone=(), geolocation=()",
        )
        resposta.headers.setdefault(
            "Content-Security-Policy",
            "default-src 'none'; frame-ancestors 'none'; base-uri 'none'",
        )
        if not app.debug and not app.testing:
            resposta.headers.setdefault(
                "Strict-Transport-Security",
                "max-age=31536000",
            )
        return resposta

    @app.errorhandler(413)
    def corpo_grande_demais(erro):
        return jsonify({"erro": "Requisição grande demais."}), 413

    @app.errorhandler(429)
    def limite_de_requisicoes_excedido(erro):
        return jsonify({
            "erro": "Muitas tentativas. Aguarde antes de tentar novamente."
        }), 429

    # Importa os modelos e cria as tabelas
    from app import models

    with app.app_context():
        db.create_all()
        _migrar_colunas_de_contas()
        _configurar_administradores_iniciais()

    @jwt.token_in_blocklist_loader
    def token_de_conta_excluida(jwt_header, jwt_payload):
        from app.models import Estudante

        try:
            estudante_id = int(jwt_payload["sub"])
        except (KeyError, TypeError, ValueError):
            return True

        estudante = db.session.get(Estudante, estudante_id)
        try:
            versao_token = int(jwt_payload["auth_version"])
        except (KeyError, TypeError, ValueError):
            return True

        if (
            estudante is None
            or estudante.is_deleted
            or estudante.auth_version != versao_token
        ):
            return True

        agora = datetime.now(timezone.utc)
        ultima_atividade = estudante.last_activity_at
        if ultima_atividade is None:
            return True
        if ultima_atividade.tzinfo is None:
            ultima_atividade = ultima_atividade.replace(tzinfo=timezone.utc)
        if agora - ultima_atividade >= timedelta(hours=1):
            return True

        # Evita um COMMIT por requisição: grava no máximo uma vez por minuto.
        if request.path not in {
            "/api/presenca",
            "/api/admin/dashboard",
        } and agora - ultima_atividade >= ATIVIDADE_INTERVALO_GRAVACAO:
            estudante.last_activity_at = agora
            db.session.commit()

        return False

    return app


def _migrar_colunas_de_contas():
    colunas = {
        coluna["name"]
        for coluna in inspect(db.engine).get_columns("estudante")
    }
    with db.engine.begin() as conexao:
        if "is_admin" not in colunas:
            conexao.execute(text(
                "ALTER TABLE estudante ADD COLUMN "
                "is_admin BOOLEAN NOT NULL DEFAULT 0"
            ))
        if "is_deleted" not in colunas:
            conexao.execute(text(
                "ALTER TABLE estudante ADD COLUMN "
                "is_deleted BOOLEAN NOT NULL DEFAULT 0"
            ))
        if "auth_version" not in colunas:
            conexao.execute(text(
                "ALTER TABLE estudante ADD COLUMN "
                "auth_version INTEGER NOT NULL DEFAULT 0"
            ))
        if "last_activity_at" not in colunas:
            conexao.execute(text(
                "ALTER TABLE estudante ADD COLUMN last_activity_at DATETIME"
            ))
        if "temas_extras" not in colunas:
            conexao.execute(text(
                "ALTER TABLE estudante ADD COLUMN temas_extras JSON"
            ))
        if "google_sub" not in colunas:
            # SQLite não aceita UNIQUE no ALTER TABLE; o índice único garante.
            conexao.execute(text(
                "ALTER TABLE estudante ADD COLUMN google_sub VARCHAR(255)"
            ))
        if "nome_original" not in colunas:
            conexao.execute(text(
                "ALTER TABLE estudante ADD COLUMN nome_original VARCHAR(120)"
            ))
        if "email_original" not in colunas:
            conexao.execute(text(
                "ALTER TABLE estudante ADD COLUMN email_original VARCHAR(150)"
            ))
        if "cargo_id" not in colunas:
            conexao.execute(text(
                "ALTER TABLE estudante ADD COLUMN cargo_id INTEGER "
                "REFERENCES cargo(id)"
            ))
        if "aceita_avisos" not in colunas:
            conexao.execute(text(
                "ALTER TABLE estudante ADD COLUMN "
                "aceita_avisos BOOLEAN NOT NULL DEFAULT 1"
            ))
        conexao.execute(text(
            "CREATE UNIQUE INDEX IF NOT EXISTS ix_estudante_google_sub "
            "ON estudante (google_sub)"
        ))
        conexao.execute(text(
            "CREATE INDEX IF NOT EXISTS ix_resultado_simulado_estudante_id "
            "ON resultado_simulado (estudante_id)"
        ))
        conexao.execute(text(
            "CREATE INDEX IF NOT EXISTS ix_resultado_simulado_data_envio "
            "ON resultado_simulado (data_envio)"
        ))
        # Contas excluídas antes do apelido userdeleted<id>.
        conexao.execute(text(
            "UPDATE estudante SET nome = 'userdeleted' || id "
            "WHERE is_deleted = 1 AND nome = 'Conta excluída'"
        ))


def _configurar_administradores_iniciais():
    from app.models import Estudante
    from app.permissoes import emails_owner

    emails = {
        email.strip().lower()
        for email in os.getenv("ADMIN_EMAILS", "").split(",")
        if email.strip()
    } | emails_owner()
    if not emails:
        return

    Estudante.query.filter(
        db.func.lower(Estudante.email).in_(emails),
        Estudante.is_deleted.is_(False),
    ).update({Estudante.is_admin: True}, synchronize_session=False)
    db.session.commit()
