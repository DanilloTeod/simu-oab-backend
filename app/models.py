from app.extensions import db # importa o db
from datetime import datetime, timezone 
# biblioteca do flask para criptografar senhas
from werkzeug.security import generate_password_hash, check_password_hash
from sqlalchemy import text

class Estudante(db.Model): # tabela estudante

    # criação da chave primaria 
    id = db.Column(db.Integer, primary_key=True)

    nome = db.Column(db.String(120), nullable=False)
    email = db.Column(db.String(150), unique=True, nullable=False)
    # Administrador com acesso total ao painel (menos a aba Cargos, que é só
    # dos owners). Quem tem só algumas áreas recebe um Cargo em cargo_id.
    is_admin = db.Column(db.Boolean, nullable=False, default=False)
    cargo_id = db.Column(db.Integer, db.ForeignKey('cargo.id'), nullable=True, index=True)
    is_deleted = db.Column(db.Boolean, nullable=False, default=False)
    auth_version = db.Column(
        db.Integer,
        nullable=False,
        default=0,
        server_default=text("0"),
    )
    last_activity_at = db.Column(db.DateTime(timezone=True), nullable=True)
    # Lista de temas extras liberados pelo admin (ids de app/temas.py).
    temas_extras = db.Column(db.JSON, nullable=True)
    # Identificador fixo da conta Google ("sub" do ID token). Fica vazio
    # para quem nunca entrou pelo Google.
    google_sub = db.Column(db.String(255), unique=True, nullable=True)
    # Nome e email que a conta tinha antes de ser excluída pelo admin com
    # os simulados mantidos. Vazios nas contas ativas e nas que o próprio
    # aluno excluiu.
    nome_original = db.Column(db.String(120), nullable=True)
    email_original = db.Column(db.String(150), nullable=True)
    # Aceita receber os avisos que o suporte manda para todos os alunos
    # (Admin → Emails → Escrever email). Emails da conta (código, senha)
    # continuam chegando de qualquer jeito.
    aceita_avisos = db.Column(
        db.Boolean, nullable=False, default=True, server_default=text("1"),
    )

    # salvando a senha hash
    senha_hash = db.Column(db.String(255), nullable=False)

    # Relacionamento (A "mágica" para buscar os simulados do aluno depois)
    # um estudante tem vários simulados, O 'backref' cria uma propriedade
    # invisível lá no simulado chamada 'estudante', para você saber de quem é a prova.
    simulados = db.relationship('ResultadoSimulado', backref='estudante', lazy=True)

    # metodos da classe
    def set_senha(self, senha_pura): # recebe a senha pura(digitada) e transforma em um hash
        self.senha_hash = generate_password_hash(senha_pura) 

    def verificar_senha(self, senha_pura): # compara os hash's 
        return check_password_hash(self.senha_hash, senha_pura)

class Sessao(db.Model):
    """Sessão revogável que permanece a mesma nas renovações do JWT."""

    id = db.Column(db.String(32), primary_key=True)
    estudante_id = db.Column(db.Integer, db.ForeignKey('estudante.id'), nullable=False, index=True)
    ultima_atividade = db.Column(db.DateTime(timezone=True), nullable=False, index=True)


class TrocaEmailPendente(db.Model):
    estudante_id = db.Column(db.Integer, db.ForeignKey('estudante.id'), primary_key=True)
    email = db.Column(db.String(150), nullable=False)
    sessao_id = db.Column(db.String(32), nullable=False)
    auth_version = db.Column(db.Integer, nullable=False)
    codigo_hash = db.Column(db.String(64), nullable=False)
    tentativas = db.Column(db.Integer, nullable=False)
    expira_em = db.Column(db.DateTime(timezone=True), nullable=False, index=True)


class Cargo(db.Model):
    """Cargo criado pelos owners no painel admin (aba Cargos).

    `permissoes` é a lista de áreas do painel que quem tem o cargo pode
    abrir (ids de app/permissoes.py).
    """
    id = db.Column(db.Integer, primary_key=True)
    nome = db.Column(db.String(60), unique=True, nullable=False)
    permissoes = db.Column(db.JSON, nullable=False, default=list)
    criado_em = db.Column(
        db.DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
    )

    membros = db.relationship('Estudante', backref='cargo', lazy=True)


class ResultadoSimulado(db.Model):
    id = db.Column(db.Integer, primary_key=True)

    # db.ForeignKey('estudante.id') relaciona o id às duas tabelas
    estudante_id = db.Column(db.Integer, db.ForeignKey('estudante.id'), nullable=False, index=True)
    edicao_prova = db.Column(db.Integer, nullable=False)
    questoes_totais = db.Column(db.Integer, nullable=False)
    questoes_corretas = db.Column(db.Integer, nullable=False)

    """
    Lista de respostas corrigidas pelo servidor (app/validators.py):
    {
    question_id: 1,          // id da questão na edição
    subject: "etica",        // matéria, tirada do gabarito do servidor
    selected_option: "a",    // alternativa marcada pelo aluno
    is_correct: true         // calculado com o gabarito do servidor
    };
    """
    respostas_marcadas = db.Column(db.JSON, nullable=False)
    data_envio = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc), index=True)


class SessaoInedita(db.Model):
    """Sessão com catálogo fixado no início e correção persistida pelo servidor."""

    id = db.Column(db.String(32), primary_key=True)
    estudante_id = db.Column(db.Integer, db.ForeignKey("estudante.id"), nullable=False, index=True)
    modo = db.Column(db.String(12), nullable=False)
    origem = db.Column(db.String(10), nullable=False)
    questoes = db.Column(db.JSON, nullable=False)
    respostas = db.Column(db.JSON, nullable=True)
    quantidade_respondida = db.Column(db.Integer, nullable=False, default=0)
    criada_em = db.Column(db.DateTime(timezone=True), nullable=False)
    corrigida_em = db.Column(db.DateTime(timezone=True), nullable=True)
    resultado_id = db.Column(
        db.Integer, db.ForeignKey("resultado_simulado.id"), unique=True, nullable=True,
    )


class Presenca(db.Model):
    session_id = db.Column(db.String(36), primary_key=True)
    estudante_id = db.Column(db.Integer, db.ForeignKey('estudante.id'), nullable=True, index=True)
    ultima_atividade = db.Column(
        db.DateTime,
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
        index=True,
    )


class RespostaRevisao(db.Model):
    """Resposta dada no modo "revisar erros".

    Fica separada de ResultadoSimulado para não contar como simulado
    concluído nem distorcer o gráfico de evolução, mas entra no cálculo
    de quais questões ainda estão pendentes de revisão.
    """
    id = db.Column(db.Integer, primary_key=True)
    estudante_id = db.Column(db.Integer, db.ForeignKey('estudante.id'), nullable=False, index=True)
    edicao_prova = db.Column(db.Integer, nullable=False)
    question_id = db.Column(db.Integer, nullable=False)
    materia = db.Column(db.String(80), nullable=False)
    alternativa_marcada = db.Column(db.String(1), nullable=False)
    acertou = db.Column(db.Boolean, nullable=False)
    data_envio = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc), index=True)


class CadastroPendente(db.Model):
    """Cadastro esperando o código enviado por email.

    A conta em Estudante só é criada quando o aluno digita o código certo,
    então toda linha de Estudante já é uma conta com email confirmado.
    Contas criadas antes desta tabela continuam valendo normalmente.
    """
    id = db.Column(db.Integer, primary_key=True)
    email = db.Column(db.String(150), unique=True, nullable=False)
    nome = db.Column(db.String(120), nullable=False)
    senha_hash = db.Column(db.String(255), nullable=False)
    # HMAC do código de 6 dígitos (o código em si não fica salvo).
    codigo_hash = db.Column(db.String(64), nullable=False)
    tentativas = db.Column(db.Integer, nullable=False, default=0)
    expira_em = db.Column(db.DateTime(timezone=True), nullable=False)
    enviado_em = db.Column(db.DateTime(timezone=True), nullable=False)


class Configuracao(db.Model):
    """Configurações do site editadas pelo admin (uma linha por assunto).

    Ex.: chave "apoio_pix" guarda o botão "Apoie o projeto".
    """
    chave = db.Column(db.String(50), primary_key=True)
    valor = db.Column(db.JSON, nullable=False)
    atualizado_em = db.Column(
        db.DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
    )
    atualizado_por = db.Column(db.Integer, db.ForeignKey('estudante.id'), nullable=True)


class Apoiador(db.Model):
    """Pessoa que avisou pelo site ("Já fiz meu Pix") que apoiou o projeto.

    O Pix não avisa o site: o admin confere no extrato do banco e manda o
    email de agradecimento pelo painel. Guardamos só o necessário para isso.
    """
    id = db.Column(db.Integer, primary_key=True)
    nome = db.Column(db.String(120), nullable=False)
    email = db.Column(db.String(150), nullable=False, index=True)
    # Valor que a pessoa disse ter enviado (opcional, ajuda a achar no extrato).
    valor = db.Column(db.Float, nullable=True)
    mensagem = db.Column(db.String(500), nullable=True)
    # Conta conectada no momento do aviso (vazio para visitantes).
    estudante_id = db.Column(db.Integer, db.ForeignKey('estudante.id'), nullable=True, index=True)
    criado_em = db.Column(
        db.DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
    )
    agradecido_em = db.Column(db.DateTime(timezone=True), nullable=True)
    agradecido_por = db.Column(db.Integer, db.ForeignKey('estudante.id'), nullable=True)
    envios = db.Column(db.Integer, nullable=False, default=0, server_default=text("0"))


class EnvioProcessado(db.Model):
    """Envios já salvos, pela chave de idempotência que o front manda.

    O front pode mandar o mesmo simulado mais de uma vez: quando o servidor
    salva mas a resposta se perde (Reload no meio do caminho, internet que
    cai) ou quando a fila do navegador reenvia depois que o servidor volta.
    Cada envio leva uma chave única no header Idempotency-Key; se a chave já
    está aqui, o servidor devolve a mesma resposta da primeira vez em vez de
    salvar de novo. Ver app/idempotencia.py.
    """
    __table_args__ = (
        db.UniqueConstraint("estudante_id", "chave", name="uq_envio_processado_chave"),
    )

    id = db.Column(db.Integer, primary_key=True)
    estudante_id = db.Column(db.Integer, db.ForeignKey('estudante.id'), nullable=False, index=True)
    chave = db.Column(db.String(64), nullable=False)
    rota = db.Column(db.String(80), nullable=False)
    status = db.Column(db.Integer, nullable=False)
    resposta = db.Column(db.JSON, nullable=False)
    criado_em = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc), nullable=False, index=True)


class Comunicado(db.Model):
    """Email escrito pelo suporte no painel admin para um ou mais alunos.

    Cada aluno recebe o seu email separado (ninguém vê o endereço de outro).
    Os envios saem em lotes (ComunicadoEnvio), puxados pelo painel, para
    respeitar o limite diário do Gmail.
    """
    id = db.Column(db.Integer, primary_key=True)
    assunto = db.Column(db.String(150), nullable=False)
    titulo = db.Column(db.String(120), nullable=True)
    corpo = db.Column(db.Text, nullable=False)
    botao_texto = db.Column(db.String(40), nullable=True)
    botao_url = db.Column(db.String(500), nullable=True)
    # "todos" (respeita quem não quer avisos) ou "selecionados".
    publico = db.Column(db.String(20), nullable=False)
    # pendente, concluido ou cancelado
    status = db.Column(db.String(20), nullable=False, default="pendente")
    total = db.Column(db.Integer, nullable=False, default=0)
    enviados = db.Column(db.Integer, nullable=False, default=0)
    falhas = db.Column(db.Integer, nullable=False, default=0)
    # Alunos que não quiseram avisos e ficaram de fora.
    ignorados = db.Column(db.Integer, nullable=False, default=0)
    criado_por = db.Column(db.Integer, db.ForeignKey('estudante.id'), nullable=True)
    criado_em = db.Column(
        db.DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
        index=True,
    )
    concluido_em = db.Column(db.DateTime(timezone=True), nullable=True)


class ComunicadoEnvio(db.Model):
    """Um aluno na fila de um Comunicado.

    Guarda só o id do aluno: o endereço é lido na hora de enviar, então
    quem troca de email ou exclui a conta não recebe no endereço antigo.
    """
    __table_args__ = (
        db.UniqueConstraint("comunicado_id", "estudante_id", name="uq_comunicado_envio"),
    )

    id = db.Column(db.Integer, primary_key=True)
    comunicado_id = db.Column(db.Integer, db.ForeignKey('comunicado.id'), nullable=False, index=True)
    estudante_id = db.Column(db.Integer, db.ForeignKey('estudante.id'), nullable=False, index=True)
    # pendente, enviando, enviado, falhou ou cancelado
    status = db.Column(db.String(20), nullable=False, default="pendente", index=True)
    tentado_em = db.Column(db.DateTime(timezone=True), nullable=True)
    enviado_em = db.Column(db.DateTime(timezone=True), nullable=True, index=True)
    erro = db.Column(db.String(200), nullable=True)


class Novidade(db.Model):
    """Atualização do site mostrada aos alunos na página /novidades.

    Escrita à mão pelo admin. Rascunho (publicada = False) só aparece no admin.
    """
    id = db.Column(db.Integer, primary_key=True)
    data = db.Column(db.Date, nullable=False, index=True)
    tipo = db.Column(db.String(20), nullable=False, default="novo")
    titulo = db.Column(db.String(120), nullable=False)
    texto = db.Column(db.Text, nullable=False)
    itens = db.Column(db.JSON, nullable=False, default=list)
    link_to = db.Column(db.String(200), nullable=True)
    link_label = db.Column(db.String(60), nullable=True)
    publicada = db.Column(db.Boolean, nullable=False, default=True)
    criado_em = db.Column(
        db.DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
    )
    atualizado_em = db.Column(
        db.DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
    )
    atualizado_por = db.Column(db.Integer, db.ForeignKey('estudante.id', ondelete='SET NULL'), nullable=True)
