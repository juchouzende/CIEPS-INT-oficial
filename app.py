
import os
import unicodedata

from werkzeug.utils import secure_filename
from uuid import uuid4
from datetime import time as horario_validacao

from datetime import date, timedelta
from flask import (
    Flask, render_template, request, redirect,
    url_for, session, flash, current_app
)
from werkzeug.security import check_password_hash, generate_password_hash
from mysql.connector import IntegrityError
from database.conexao import conectar
from dotenv import load_dotenv

load_dotenv()


app = Flask(__name__)
# CONFIGURAÇÃO DAS IMAGENS DOS AVISOS
EXTENSOES_IMAGEM = {"png", "jpg", "jpeg", "webp"}

PASTA_UPLOADS = os.path.join(
    app.static_folder,
    "uploads",
    "avisos"
)

app.config["UPLOAD_FOLDER"] = PASTA_UPLOADS

os.makedirs(PASTA_UPLOADS, exist_ok=True)

# A chave precisa permanecer igual entre execuções do Flask.
# Se houver FLASK_SECRET_KEY no .env, ela será usada; caso contrário,
# usamos uma chave local fixa para não invalidar a sessão a cada reinício.
_chave_sessao = "CIEPS-INT-chave-local-estavel-2026-nao-alterar"
app.secret_key = _chave_sessao
app.config["PERMANENT_SESSION_LIFETIME"] = timedelta(days=30)
# Cookie exclusivo do CIEPS INT para evitar conflito com outros projetos Flask
# executados no mesmo navegador. A chave secreta deve permanecer igual entre execuções.
app.config["SESSION_COOKIE_NAME"] = "cieps_int_session"
app.config["SESSION_COOKIE_PATH"] = "/"
app.config["SESSION_COOKIE_DOMAIN"] = None
app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
app.config["SESSION_COOKIE_SECURE"] = False  # desenvolvimento local em http://127.0.0.1:5000
app.config["SESSION_REFRESH_EACH_REQUEST"] = True

AREAS_DISPONIVEIS = [
    {"valor": "esporte", "nome": "Esporte"},
    {"valor": "cultura", "nome": "Cultura"},
    {"valor": "biblioteca", "nome": "Biblioteca"},
    {"valor": "cantina", "nome": "Cantina"},
    {"valor": "ciencia", "nome": "Ciência"}
]


# =====================================================
# FUNÇÕES AUXILIARES
# =====================================================

def redirecionar_painel(tipo):
    if tipo == "aluno":
        return redirect(url_for("painel_aluno"))
    if tipo == "professor":
        return redirect(url_for("painel_professor"))
    if tipo == "administrador":
        return redirect(url_for("painel_administrador"))
    session.clear()
    return redirect(url_for("login"))


def _usuario_logado_com_tipo(tipo_esperado):
    """
    Confere a sessao. Se o navegador ainda tiver uma sessao valida com
    usuario_id, mas sem o campo tipo (por atualizacoes anteriores), recupera
    o tipo diretamente do banco, sem encerrar o acesso do usuario.
    """
    usuario_id = session.get("usuario_id")
    if not usuario_id:
        current_app.logger.warning(
            "Acesso protegido sem usuario_id na sessao. tipo_esperado=%s caminho=%s host=%s cookie_cieps_presente=%s",
            tipo_esperado, request.path, request.host,
            bool(request.cookies.get(app.config["SESSION_COOKIE_NAME"]))
        )
        return False

    if session.get("tipo") == tipo_esperado:
        return True

    conexao = None
    cursor = None
    try:
        conexao = conectar()
        cursor = conexao.cursor(dictionary=True)
        cursor.execute(
            "SELECT tipo, ativo FROM usuarios WHERE id = %s LIMIT 1",
            (usuario_id,)
        )
        usuario = cursor.fetchone()

        if usuario and usuario.get("ativo") and usuario.get("tipo") == tipo_esperado:
            session["tipo"] = usuario["tipo"]
            session.permanent = True
            session.modified = True
            return True

        current_app.logger.warning(
            "Acesso protegido sem sessao valida. tipo_esperado=%s usuario_id=%r "
            "tipo_sessao=%r caminho=%s host=%s cookie_presente=%s",
            tipo_esperado,
            usuario_id,
            session.get("tipo"),
            request.path,
            request.host,
            bool(request.cookies.get(app.config["SESSION_COOKIE_NAME"]))
        )
        return False
    except Exception:
        current_app.logger.exception(
            "Falha ao validar sessao. usuario_id=%r tipo_esperado=%s caminho=%s",
            usuario_id, tipo_esperado, request.path
        )
        return False
    finally:
        if cursor:
            cursor.close()
        if conexao:
            conexao.close()


def administrador_logado():
    return _usuario_logado_com_tipo("administrador")


def professor_logado():
    return _usuario_logado_com_tipo("professor")


def aluno_logado():
    return _usuario_logado_com_tipo("aluno")


def voltar_admin(area):
    return redirect(url_for("painel_administrador") + "#" + area)


def professor_tem_permissao(area):
    if not professor_logado():
        return False

    permissao = executar_consulta(
        """
        SELECT area
        FROM permissoes_professor
        WHERE professor_id = %s AND area = %s
        LIMIT 1
        """,
        (session["usuario_id"], area),
        buscar=True
    )

    return bool(permissao)


def pode_gerenciar_cultura():
    return (
        administrador_logado()
        or (
            professor_logado()
            and professor_tem_permissao("cultura")
        )
    )


def voltar_cultura():
    if professor_logado():
        return redirect(url_for("painel_professor") + "#cultura")

    return redirect(url_for("painel_administrador") + "#cultura")


def executar_consulta(sql, valores=(), buscar=False, varios=False):
    conexao = conectar()
    cursor = conexao.cursor(dictionary=True)
    try:
        cursor.execute(sql, valores)
        if buscar:
            return cursor.fetchall() if varios else cursor.fetchone()
        conexao.commit()
        return True
    finally:
        cursor.close()
        conexao.close()

def garantir_coluna_analisada(cursor, tabela):
    """Cria a coluna de controle somente se ela ainda não existir."""
    cursor.execute(
        """
        SELECT COUNT(*) AS total
        FROM INFORMATION_SCHEMA.COLUMNS
        WHERE TABLE_SCHEMA = DATABASE()
          AND TABLE_NAME = %s
          AND COLUMN_NAME = 'analisada'
        """,
        (tabela,)
    )
    resultado = cursor.fetchone()
    if not resultado or resultado["total"] == 0:
        cursor.execute(
            f"ALTER TABLE `{tabela}` ADD COLUMN `analisada` TINYINT(1) NOT NULL DEFAULT 0"
        )

   
def professor_educacao_fisica_logado():

    if not professor_logado():
        return False

    materias = executar_consulta(
        """
        SELECT DISTINCT m.nome
        FROM materias m
        INNER JOIN turma_materias tm
            ON tm.materia_id = m.id
        INNER JOIN turmas t
            ON t.id = tm.turma_id
        WHERE tm.professor_id = %s
           OR t.professor_id = %s
        """,
        (
            session["usuario_id"],
            session["usuario_id"]
        ),
        buscar=True,
        varios=True
    )

    for materia in materias:
        nome = unicodedata.normalize(
            "NFKD", materia["nome"] or ""
        ).encode("ASCII", "ignore").decode("ASCII").strip().lower()

        if nome == "educacao fisica":
            return True

    return False

def validar_id(valor):
    try:
        return int(valor)
    except (TypeError, ValueError):
        return None


def mensagem_erro(texto, area):
    flash(texto, "erro")
    return voltar_admin(area)

@app.before_request
def registrar_estado_sessao():
    # Diagnostico objetivo para descobrir se o navegador deixou de enviar o cookie.
    if request.path.startswith(("/admin", "/professor")) and request.endpoint not in ("login",):
        current_app.logger.debug(
            "Sessao recebida: caminho=%s host=%s usuario_id=%r tipo=%r cookie_presente=%s",
            request.path, request.host, session.get("usuario_id"), session.get("tipo"),
            bool(request.cookies.get(app.config["SESSION_COOKIE_NAME"]))
        )


# =====================================================
# INÍCIO E LOGIN
# =====================================================


@app.route("/")
def inicio():
    return render_template("index.html")


@app.route("/login", methods=["GET", "POST"])
def login():
    erro = None

    if request.method == "POST":
        perfil = request.form.get("perfil", "").strip().lower()
    else:
        perfil = request.args.get("perfil", "").strip().lower()

    if perfil not in ["aluno", "professor", "administrador"]:
        perfil = ""

    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        senha = request.form.get("senha", "")

        conexao = conectar()
        cursor = conexao.cursor(dictionary=True)

        try:
            cursor.execute(
                """
                SELECT id, nome, email, senha_hash, tipo
                FROM usuarios
                WHERE email = %s AND ativo = TRUE
                """,
                (email,)
            )

            usuario = cursor.fetchone()

        finally:
            cursor.close()
            conexao.close()

        if usuario and check_password_hash(usuario["senha_hash"], senha):

            # Verifica se o usuário pertence à área escolhida
            if perfil and usuario["tipo"].lower() != perfil:
                erro = "Esta conta não pertence à área selecionada."

            else:
                session.clear()
                session.permanent = True
                session["usuario_id"] = usuario["id"]
                session["nome"] = usuario["nome"]
                session["tipo"] = usuario["tipo"]
                current_app.logger.info(
                    "Login concluido. usuario_id=%s tipo=%s host=%s",
                    usuario["id"], usuario["tipo"], request.host
                )

                return redirecionar_painel(usuario["tipo"])

        else:
            erro = "E-mail ou senha incorretos."

    return render_template("login.html", erro=erro, perfil=perfil)


# =====================================================
# PAINEL DO ALUNO
# =====================================================

@app.route("/aluno")
def painel_aluno():

    if not aluno_logado():
        return redirect(url_for("login"))

    conexao = conectar()
    cursor = conexao.cursor(dictionary=True)

    try:
        cursor.execute(
            """
            SELECT id, nome, email, tipo, matricula
            FROM usuarios
            WHERE id = %s AND ativo = TRUE
            """,
            (session["usuario_id"],)
        )

        aluno = cursor.fetchone()

        if not aluno:
            current_app.logger.warning(
                "Sessão de aluno encerrada: usuário ausente ou inativo. usuario_id=%r",
                session.get("usuario_id")
            )
            session.clear()
            return redirect(url_for("login"))

        cursor.execute(
            """
            SELECT t.id, t.nome, t.ano_letivo
            FROM alunos_turmas at
            INNER JOIN turmas t ON t.id = at.turma_id
            WHERE at.aluno_id = %s
            """,
            (session["usuario_id"],)
        )

        turma = cursor.fetchone()

        cursor.execute(
            """
            SELECT DISTINCT
                m.id,
                m.nome,
                m.descricao,
                p.nome AS professor
            FROM alunos_turmas at
            INNER JOIN turma_materias tm
                ON tm.turma_id = at.turma_id
            INNER JOIN materias m
                ON m.id = tm.materia_id
            LEFT JOIN usuarios p
                ON p.id = tm.professor_id
            WHERE at.aluno_id = %s
            ORDER BY m.nome
            """,
            (session["usuario_id"],)
        )

        materias = cursor.fetchall()

        # ESPAÇOS ESPORTIVOS
        cursor.execute(
            """
            SELECT id, nome, tipo, descricao, capacidade
            FROM espacos_esportivos
            WHERE ativo = TRUE
            ORDER BY nome
            """
        )

        espacos = cursor.fetchall()

        # DESEMPENHO DO ALUNO
        cursor.execute(
            """
            SELECT
                d.id,
                d.modalidade,
                d.atividade,
                d.resultado,
                d.observacoes,
                d.data_registro,
                p.nome AS professor
            FROM desempenho_esportivo d
            LEFT JOIN usuarios p
                ON p.id = d.professor_id
            WHERE d.aluno_id = %s
            ORDER BY d.data_registro DESC, d.id DESC
            """,
            (session["usuario_id"],)
        )

        desempenho_esportivo = cursor.fetchall()

        # PRÓXIMOS EVENTOS ESPORTIVOS
        cursor.execute(
            """
            SELECT
                id,
                titulo,
                descricao,
                data_evento,
                horario,
                local
            FROM eventos_esportivos
            WHERE ativo = TRUE
              AND data_evento >= CURDATE()
            ORDER BY data_evento, horario
            """
        )

        eventos_esportivos = cursor.fetchall()

        # PUBLICAÇÕES CULTURAIS
        cursor.execute(
            """
            SELECT
                p.id,
                p.autor_id,
                p.titulo,
                p.descricao,
                p.tipo,
                p.arquivo_url,
                p.criado_em,
                u.nome AS autor
            FROM publicacoes_culturais p
            LEFT JOIN usuarios u ON u.id = p.autor_id
            ORDER BY p.criado_em DESC
            """
        )

        publicacoes = cursor.fetchall()

                # EMPRÉSTIMOS DO ALUNO
        cursor.execute(
            """
            SELECT
                e.id,
                e.data_emprestimo,
                e.data_devolucao_prevista,
                e.data_devolucao,
                e.status,
                l.titulo AS livro
            FROM emprestimos e
            INNER JOIN livros l ON l.id = e.livro_id
            WHERE e.aluno_id = %s
            ORDER BY e.data_emprestimo DESC
            """,
            (session["usuario_id"],)
        )

        emprestimos = cursor.fetchall()

        # EVENTOS CULTURAIS
        cursor.execute(
            """
            SELECT
                id,
                titulo,
                tipo,
                descricao,
                data_evento,
                horario,
                local,
                imagem_url
            FROM eventos_culturais
            WHERE ativo = TRUE
                AND data_evento >= CURDATE()
            ORDER BY data_evento, horario
            """
        )

        eventos_culturais = cursor.fetchall()

        # LIVROS DISPONÍVEIS
        cursor.execute(
            """
            SELECT id, titulo, autor, categoria, disponiveis
            FROM livros
            WHERE disponiveis > 0
            ORDER BY titulo
            """
        )

        livros = cursor.fetchall()

                # CARDÁPIO FIXO DA CANTINA (SEGUNDA A SEXTA)
        cursor.execute(
            """
            SELECT dia_semana, descricao, publicado
            FROM cardapio_cantina
            """
        )
        registros_cardapio = cursor.fetchall()

        cardapio_por_dia = {
            registro["dia_semana"]: registro
            for registro in registros_cardapio
        }

        dias_semana = [
            ("segunda", "Segunda-feira"),
            ("terca", "Terça-feira"),
            ("quarta", "Quarta-feira"),
            ("quinta", "Quinta-feira"),
            ("sexta", "Sexta-feira")
        ]

        cardapio_semanal = []

        for chave, nome in dias_semana:
            registro = cardapio_por_dia.get(chave, {})

            descricao = ""
            if registro and registro.get("publicado"):
                descricao = registro.get("descricao", "")

            cardapio_semanal.append({
                "dia_semana": chave,
                "nome": nome,
                "descricao": descricao
            })
        
        # PROJETOS CIENTÍFICOS
        # Projetos sem turma são exibidos para todos os alunos.
        # Projetos com turma aparecem somente para os alunos daquela turma.
        cursor.execute(
            """
            SELECT
                p.id,
                p.titulo,
                p.descricao,
                p.status,
                p.criado_em,
                p.imagem_url
            FROM projetos_ciencia p
            WHERE p.turma_id IS NULL
               OR EXISTS (
                    SELECT 1
                    FROM alunos_turmas at
                    WHERE at.turma_id = p.turma_id
                      AND at.aluno_id = %s
               )
            ORDER BY p.criado_em DESC
            """,
            (session["usuario_id"],)
        )

        projetos = cursor.fetchall()

                # AVISOS DESTINADOS AOS ALUNOS OU A TODA A COMUNIDADE
        cursor.execute(
            """
            SELECT
                id,
                titulo,
                mensagem,
                area,
                imagem_url,
                data_publicacao
            FROM avisos
            WHERE publico IN ('aluno', 'todos')
            ORDER BY data_publicacao DESC, id DESC
            """
        )
        avisos_aluno = cursor.fetchall()

    finally:
        cursor.close()
        conexao.close()

    return render_template(
        "painel_aluno.html",
        aluno=aluno,
        turma=turma,
        materias=materias,
        espacos=espacos,
        desempenho_esportivo=desempenho_esportivo,
        eventos_esportivos=eventos_esportivos,
        publicacoes=publicacoes,
        emprestimos=emprestimos,
        livros=livros,
        cardapio_semanal=cardapio_semanal,
        projetos=projetos,
        avisos_aluno=avisos_aluno,
        eventos_culturais=eventos_culturais,
    )

# =====================================================
# PAINEL DO PROFESSOR
# =====================================================


@app.route("/professor")
def painel_professor():

    if not professor_logado():
        return redirect(url_for("login"))

    professor_id = session["usuario_id"]

    conexao = conectar()
    cursor = conexao.cursor(dictionary=True)

    try:
        # DADOS DO PROFESSOR
        cursor.execute(
            """
            SELECT id, nome, email, tipo
            FROM usuarios
            WHERE id = %s
              AND ativo = TRUE
              AND tipo = 'professor'
            """,
            (professor_id,)
        )

        professor = cursor.fetchone()

        if not professor:
            current_app.logger.warning(
                "Sessão de professor encerrada: usuário ausente ou inativo. usuario_id=%r",
                session.get("usuario_id")
            )
            session.clear()
            return redirect(url_for("login"))

        # PERMISSÕES DO PROFESSOR
        cursor.execute(
            """
            SELECT area
            FROM permissoes_professor
            WHERE professor_id = %s
            ORDER BY area
            """,
            (professor_id,)
        )

        permissoes = cursor.fetchall()

        # TURMAS DO PROFESSOR
        cursor.execute(
            """
            SELECT DISTINCT
                t.id,
                t.nome,
                t.ano_letivo
            FROM turmas t
            LEFT JOIN turma_materias tm
                ON tm.turma_id = t.id
            WHERE t.professor_id = %s
               OR tm.professor_id = %s
            ORDER BY t.nome
            """,
            (professor_id, professor_id)
        )

        turmas = cursor.fetchall()

        # AGENDAMENTOS SOLICITADOS PELO PROFESSOR
        cursor.execute(
            """
            SELECT id, titulo, descricao, local, data_agendamento,
                   horario_inicio, horario_fim, status, criado_em
            FROM agendamentos
            WHERE usuario_id = %s
            ORDER BY data_agendamento DESC, horario_inicio DESC
            """,
            (professor_id,)
        )
        agendamentos_professor = cursor.fetchall()

        # MATÉRIAS DO PROFESSOR
        cursor.execute(
            """
            SELECT DISTINCT
                tm.id,
                m.nome AS nome,
                m.descricao AS descricao,
                t.nome AS turma_nome,
                t.ano_letivo AS ano_letivo
            FROM turma_materias tm
            INNER JOIN turmas t
                ON t.id = tm.turma_id
            INNER JOIN materias m
                ON m.id = tm.materia_id
            WHERE tm.professor_id = %s
               OR t.professor_id = %s
            ORDER BY t.nome, m.nome
            """,
            (professor_id, professor_id)
        )

        materias = cursor.fetchall()

                # VERIFICA SE O PROFESSOR LECIONA EDUCAÇÃO FÍSICA
        professor_educacao_fisica = any(
            unicodedata.normalize(
                "NFKD", materia["nome"] or ""
            ).encode("ASCII", "ignore").decode("ASCII").strip().lower()
            == "educacao fisica"
            for materia in materias
        )

        # LISTAS ESPORTIVAS
        alunos_esporte = []
        registros_esportivos = []
        eventos_esportivos = []

        # SOMENTE PROFESSORES DE EDUCAÇÃO FÍSICA
        # PODEM CARREGAR AS INFORMAÇÕES DE ESPORTE
        if professor_educacao_fisica:

            # ALUNOS DAS TURMAS DO PROFESSOR
            cursor.execute(
                """
                SELECT DISTINCT
                    u.id,
                    u.nome,
                    u.matricula,
                    t.nome AS turma
                FROM usuarios u
                INNER JOIN alunos_turmas at
                    ON at.aluno_id = u.id
                INNER JOIN turmas t
                    ON t.id = at.turma_id
                LEFT JOIN turma_materias tm
                    ON tm.turma_id = t.id
                WHERE u.tipo = 'aluno'
                  AND u.ativo = TRUE
                  AND (
                        t.professor_id = %s
                        OR tm.professor_id = %s
                  )
                ORDER BY t.nome, u.nome
                """,
                (professor_id, professor_id)
            )

            alunos_esporte = cursor.fetchall()

            # DESEMPENHOS REGISTRADOS PELO PROFESSOR
            cursor.execute(
                """
                SELECT
                    d.id,
                    d.aluno_id,
                    d.modalidade,
                    d.atividade,
                    d.resultado,
                    d.observacoes,
                    d.data_registro,
                    u.nome AS aluno
                FROM desempenho_esportivo d
                INNER JOIN usuarios u
                    ON u.id = d.aluno_id
                WHERE d.professor_id = %s
                ORDER BY d.data_registro DESC, d.id DESC
                """,
                (professor_id,)
            )

            registros_esportivos = cursor.fetchall()

            # EVENTOS CADASTRADOS PELO PROFESSOR
            cursor.execute(
                """
                SELECT
                    id,
                    titulo,
                    descricao,
                    data_evento,
                    horario,
                    local,
                    ativo
                FROM eventos_esportivos
                WHERE professor_id = %s
                ORDER BY data_evento DESC
                """,
                (professor_id,)
            )

            eventos_esportivos = cursor.fetchall()

    finally:
        cursor.close()
        conexao.close()

    return render_template(
        "painel_professor.html",
        professor=professor,
        permissoes=permissoes,
        turmas=turmas,
        materias=materias,
        professor_educacao_fisica=professor_educacao_fisica,
        alunos_esporte=alunos_esporte,
        registros_esportivos=registros_esportivos,
        eventos_esportivos=eventos_esportivos,
        agendamentos_professor=agendamentos_professor
    )

# =====================================================
# PAINEL DO ADMINISTRADOR
# =====================================================

@app.route("/admin")
def painel_administrador():
    if not administrador_logado():
        return redirect(url_for("login"))

    conexao = conectar()
    cursor = conexao.cursor(dictionary=True)

    try:
        cursor.execute(
            """
            SELECT id, nome, email, tipo
            FROM usuarios
            WHERE id = %s AND ativo = TRUE
            """,
            (session["usuario_id"],)
        )
        administrador = cursor.fetchone()

        if not administrador:
            current_app.logger.warning(
                "Sessão administrativa encerrada: usuário ausente ou inativo. usuario_id=%r",
                session.get("usuario_id")
            )
            session.clear()
            return redirect(url_for("login"))

        # Controle de análise das sugestões: adiciona a coluna sem apagar dados.
        garantir_coluna_analisada(cursor, "sugestoes_livros")
        garantir_coluna_analisada(cursor, "sugestoes_cantina")
        conexao.commit()

        cursor.execute(
            """
            SELECT id, nome, email, tipo, matricula, ativo, criado_em
            FROM usuarios ORDER BY nome
            """
        )
        usuarios = cursor.fetchall()

        cursor.execute(
            """
            SELECT id, nome, email FROM usuarios
            WHERE tipo = 'professor' AND ativo = TRUE
            ORDER BY nome
            """
        )
        professores = cursor.fetchall()

        permissoes_por_professor = {
            p["id"]: [] for p in professores
        }

        cursor.execute("SELECT professor_id, area FROM permissoes_professor")
        for permissao in cursor.fetchall():
            if permissao["professor_id"] in permissoes_por_professor:
                permissoes_por_professor[permissao["professor_id"]].append(
                    permissao["area"]
                )

        cursor.execute(
            """
            SELECT t.id, t.nome, t.ano_letivo, t.professor_id,
                   u.nome AS professor
            FROM turmas t
            LEFT JOIN usuarios u ON u.id = t.professor_id
            ORDER BY t.ano_letivo DESC, t.nome
            """
        )
        turmas = cursor.fetchall()

        cursor.execute("SELECT id, nome, descricao FROM materias ORDER BY nome")
        materias = cursor.fetchall()

        cursor.execute(
            """
            SELECT tm.id, tm.turma_id, tm.materia_id, tm.professor_id,
                   t.nome AS turma, t.ano_letivo, m.nome AS materia,
                   u.nome AS professor
            FROM turma_materias tm
            INNER JOIN turmas t ON t.id = tm.turma_id
            INNER JOIN materias m ON m.id = tm.materia_id
            LEFT JOIN usuarios u ON u.id = tm.professor_id
            ORDER BY t.nome, m.nome
            """
        )
        atribuicoes = cursor.fetchall()

        cursor.execute(
            """
            SELECT at.id, at.aluno_id, at.turma_id, u.nome AS aluno,
                   u.email, t.nome AS turma, t.ano_letivo
            FROM alunos_turmas at
            INNER JOIN usuarios u ON u.id = at.aluno_id
            INNER JOIN turmas t ON t.id = at.turma_id
            ORDER BY t.nome, u.nome
            """
        )
        matriculas = cursor.fetchall()

        cursor.execute(
            """
            SELECT id, nome, email FROM usuarios
            WHERE tipo = 'aluno' AND ativo = TRUE ORDER BY nome
            """
        )
        alunos = cursor.fetchall()

        cursor.execute(
            "SELECT id, nome, tipo, descricao, capacidade, ativo FROM espacos_esportivos ORDER BY nome"
        )
        espacos = cursor.fetchall()

                # EVENTOS ESPORTIVOS
        cursor.execute(
            """
            SELECT
                e.id,
                e.titulo,
                e.descricao,
                e.data_evento,
                e.horario,
                e.local,
                e.ativo,
                u.nome AS responsavel
            FROM eventos_esportivos e
            LEFT JOIN usuarios u ON u.id = e.professor_id
            ORDER BY e.data_evento, e.horario
            """
        )
        eventos_esportivos_admin = cursor.fetchall()

                # AVISOS
        cursor.execute(
            """
            SELECT
                a.id,
                a.titulo,
                a.mensagem,
                a.publico,
                a.area,
                a.imagem_url,
                a.data_publicacao,
                u.nome AS autor
            FROM avisos a
            LEFT JOIN usuarios u ON u.id = a.autor_id
            ORDER BY a.data_publicacao DESC
            """
        )
        avisos = cursor.fetchall()

        cursor.execute("SELECT id, titulo, autor, categoria, isbn, quantidade, disponiveis FROM livros ORDER BY titulo")
        livros = cursor.fetchall()

        cursor.execute(
            """
            SELECT e.id, e.livro_id, e.aluno_id, e.data_emprestimo,
                   e.data_devolucao_prevista, e.data_devolucao, e.status,
                   l.titulo AS livro, u.nome AS aluno
            FROM emprestimos e
            INNER JOIN livros l ON l.id = e.livro_id
            INNER JOIN usuarios u ON u.id = e.aluno_id
            ORDER BY e.data_emprestimo DESC
            """
        )
        
        emprestimos = cursor.fetchall()

        # SUGESTÕES DE LIVROS
        cursor.execute(
            """
            SELECT
                s.id,
                s.aluno_id,
                s.titulo_livro,
                s.autor,
                s.justificativa,
                s.criado_em,
                s.analisada,
                u.nome AS aluno,
                u.email AS email_aluno
            FROM sugestoes_livros s
            INNER JOIN usuarios u ON u.id = s.aluno_id
            WHERE s.analisada = 0
            ORDER BY s.criado_em DESC
            """
        )
        sugestoes_livros = cursor.fetchall()


        # SUGESTÕES DA CANTINA
        cursor.execute("""
            SELECT
                s.id,
                s.aluno_id,
                s.mensagem,
                s.analisada,
                u.nome AS aluno,
                u.email AS email_aluno
            FROM sugestoes_cantina s
            INNER JOIN usuarios u ON u.id = s.aluno_id
            WHERE s.analisada = 0
            ORDER BY s.id DESC
        """)
        sugestoes_cantina = cursor.fetchall()

        # CARDÁPIO FIXO DA CANTINA: DIAS RECORRENTES, SEM DATAS
        cursor.execute(
            """
            SELECT dia_semana, descricao, publicado
            FROM cardapio_cantina
            """
        )
        registros_cardapio = cursor.fetchall()

        cardapio_por_dia = {
            registro["dia_semana"]: registro
            for registro in registros_cardapio
        }

        dias_semana = [
            ("segunda", "Segunda-feira"),
            ("terca", "Terça-feira"),
            ("quarta", "Quarta-feira"),
            ("quinta", "Quinta-feira"),
            ("sexta", "Sexta-feira")
        ]

        dias_cardapio = []
        for chave, nome in dias_semana:
            registro = cardapio_por_dia.get(chave, {})
            dias_cardapio.append({
                "chave": chave,
                "nome": nome,
                "descricao": registro.get("descricao", ""),
                "publicado": bool(registro.get("publicado", False))
            })

        cursor.execute(
            """
            SELECT p.id, p.autor_id, p.turma_id, p.titulo, p.descricao,
                   p.status, p.criado_em, u.nome AS autor, t.nome AS turma
            FROM projetos_ciencia p
            LEFT JOIN usuarios u ON u.id = p.autor_id
            LEFT JOIN turmas t ON t.id = p.turma_id
            ORDER BY p.criado_em DESC
            """
        )
        projetos = cursor.fetchall()

        cursor.execute(
            """
            SELECT p.id, p.autor_id, p.titulo, p.descricao, p.tipo,
                   p.arquivo_url, p.criado_em, u.nome AS autor
            FROM publicacoes_culturais p
            LEFT JOIN usuarios u ON u.id = p.autor_id
            ORDER BY p.criado_em DESC
            """
        )
        publicacoes = cursor.fetchall()

        cursor.execute(
            """
            SELECT a.id, a.usuario_id, a.titulo, a.descricao, a.local,
                   a.data_agendamento, a.horario_inicio, a.horario_fim,
                   a.status, u.nome AS usuario
            FROM agendamentos a
            INNER JOIN usuarios u ON u.id = a.usuario_id
            WHERE u.tipo = 'professor'
            ORDER BY FIELD(a.status, 'pendente', 'aprovado', 'recusado', 'cancelado'),
                     a.data_agendamento ASC, a.horario_inicio ASC
            """
        )
        agendamentos = cursor.fetchall()
        # EVENTOS CULTURAIS
        cursor.execute(
            """
            SELECT
                id,
                titulo,
                tipo,
                descricao,
                data_evento,
                horario,
                local,
                ativo
            FROM eventos_culturais
            ORDER BY data_evento DESC
            """
        )
        eventos_culturais_admin = cursor.fetchall()

    finally:
        cursor.close()
        conexao.close()

    return render_template(
        "painel_admin.html",
        administrador=administrador,
        usuarios=usuarios,
        professores=professores,
        permissoes_por_professor=permissoes_por_professor,
        areas_disponiveis=AREAS_DISPONIVEIS,
        turmas=turmas,
        materias=materias,
        atribuicoes=atribuicoes,
        matriculas=matriculas,
        alunos=alunos,
        espacos=espacos,
        avisos=avisos,
        livros=livros,
        emprestimos=emprestimos,
        dias_cardapio=dias_cardapio,
        projetos=projetos,
        publicacoes=publicacoes,
        agendamentos=agendamentos,
        sugestoes_livros=sugestoes_livros,
        sugestoes_cantina=sugestoes_cantina,
        eventos_esportivos_admin=eventos_esportivos_admin,
        eventos_culturais_admin=eventos_culturais_admin,
    )


# =====================================================
# USUÁRIOS
# =====================================================

@app.route("/admin/usuarios/cadastrar", methods=["POST"])
def cadastrar_usuario():
    if not administrador_logado():
        return redirect(url_for("login"))

    nome = request.form.get("nome", "").strip()
    email = request.form.get("email", "").strip().lower()
    senha = request.form.get("senha", "")
    tipo = request.form.get("tipo", "").strip().lower()
    matricula = request.form.get("matricula", "").strip() or None

    if not nome or not email or not senha or tipo not in ["aluno", "professor"]:
        return mensagem_erro("Preencha os campos obrigatórios corretamente.", "usuarios")

    if len(senha) < 8:
        return mensagem_erro("A senha precisa ter pelo menos 8 caracteres.", "usuarios")

    conexao = None
    cursor = None
    try:
        conexao = conectar()
        cursor = conexao.cursor()
        cursor.execute(
            """
            INSERT INTO usuarios (nome, email, senha_hash, tipo, matricula)
            VALUES (%s, %s, %s, %s, %s)
            """,
            (nome, email, generate_password_hash(senha), tipo, matricula)
        )
        conexao.commit()
        flash("Usuário cadastrado com sucesso!", "sucesso")
    except IntegrityError:
        if conexao:
            conexao.rollback()
        flash("E-mail ou matrícula já cadastrados.", "erro")
    except Exception:
        current_app.logger.exception("Falha ao executar a operacao em %s", request.path)
        if conexao:
            conexao.rollback()
        flash("Não foi possível cadastrar o usuário.", "erro")
    finally:
        if cursor:
            cursor.close()
        if conexao:
            conexao.close()
    return voltar_admin("usuarios")


@app.route("/admin/usuarios/<int:usuario_id>/editar", methods=["POST"])
def editar_usuario(usuario_id):
    if not administrador_logado():
        return redirect(url_for("login"))

    nome = request.form.get("nome", "").strip()
    email = request.form.get("email", "").strip().lower()
    matricula = request.form.get("matricula", "").strip() or None

    if not nome or not email:
        return mensagem_erro("Nome e e-mail são obrigatórios.", "usuarios")

    conexao = conectar()
    cursor = conexao.cursor()
    try:
        cursor.execute(
            """
            UPDATE usuarios SET nome = %s, email = %s, matricula = %s
            WHERE id = %s
            """,
            (nome, email, matricula, usuario_id)
        )
        conexao.commit()
        if usuario_id == session["usuario_id"]:
            session["nome"] = nome
        flash("Usuário atualizado com sucesso!", "sucesso")
    except Exception:
        current_app.logger.exception("Falha ao executar a operacao em %s", request.path)
        conexao.rollback()
        flash("Não foi possível editar o usuário.", "erro")
    finally:
        cursor.close()
        conexao.close()
    return voltar_admin("usuarios")


@app.route("/admin/usuarios/<int:usuario_id>/situacao", methods=["POST"])
def alterar_situacao_usuario(usuario_id):
    if not administrador_logado():
        return redirect(url_for("login"))

    if usuario_id == session["usuario_id"]:
        return mensagem_erro("Você não pode desativar sua própria conta.", "usuarios")

    conexao = conectar()
    cursor = conexao.cursor()
    try:
        cursor.execute(
            "UPDATE usuarios SET ativo = NOT ativo WHERE id = %s",
            (usuario_id,)
        )
        conexao.commit()
        flash("Situação do usuário atualizada!", "sucesso")
    except Exception:
        current_app.logger.exception("Falha ao executar a operacao em %s", request.path)
        conexao.rollback()
        flash("Não foi possível alterar a situação.", "erro")
    finally:
        cursor.close()
        conexao.close()
    return voltar_admin("usuarios")


# =====================================================
# PERMISSÕES
# =====================================================

@app.route("/admin/professores/<int:professor_id>/permissoes", methods=["POST"])
def salvar_permissoes_professor(professor_id):
    if not administrador_logado():
        return redirect(url_for("login"))

    areas = request.form.getlist("areas")
    validas = [a["valor"] for a in AREAS_DISPONIVEIS]

    if any(area not in validas for area in areas):
        return mensagem_erro("Área inválida selecionada.", "permissoes")

    conexao = conectar()
    cursor = conexao.cursor()
    try:
        cursor.execute(
            "DELETE FROM permissoes_professor WHERE professor_id = %s",
            (professor_id,)
        )
        if areas:
            cursor.executemany(
                "INSERT INTO permissoes_professor (professor_id, area) VALUES (%s, %s)",
                [(professor_id, area) for area in set(areas)]
            )
        conexao.commit()
        flash("Permissões atualizadas!", "permissao_sucesso")
    except Exception:
        current_app.logger.exception("Falha ao executar a operacao em %s", request.path)
        conexao.rollback()
        flash("Não foi possível salvar as permissões.", "permissao_erro")
    finally:
        cursor.close()
        conexao.close()
    return voltar_admin("permissoes")


# =====================================================
# TURMAS
# =====================================================

@app.route("/admin/turmas/cadastrar", methods=["POST"])
def cadastrar_turma():
    if not administrador_logado():
        return redirect(url_for("login"))

    nome = request.form.get("nome", "").strip()
    ano = validar_id(request.form.get("ano_letivo"))
    professor_id = request.form.get("professor_id", "").strip() or None

    if not nome or not ano or not 2000 <= ano <= 2100:
        return mensagem_erro("Informe nome e ano letivo válidos.", "turmas")

    conexao = conectar()
    cursor = conexao.cursor()
    try:
        cursor.execute(
            "INSERT INTO turmas (nome, ano_letivo, professor_id) VALUES (%s, %s, %s)",
            (nome, ano, professor_id)
        )
        conexao.commit()
        flash("Turma cadastrada com sucesso!", "sucesso")
    except Exception:
        current_app.logger.exception("Falha ao executar a operacao em %s", request.path)
        conexao.rollback()
        flash("Não foi possível cadastrar a turma.", "erro")
    finally:
        cursor.close()
        conexao.close()
    return voltar_admin("turmas")


@app.route("/admin/turmas/<int:turma_id>/editar", methods=["POST"])
def editar_turma(turma_id):
    if not administrador_logado():
        return redirect(url_for("login"))

    nome = request.form.get("nome", "").strip()
    ano = validar_id(request.form.get("ano_letivo"))
    professor_id = request.form.get("professor_id", "").strip() or None

    if not nome or not ano or not 2000 <= ano <= 2100:
        return mensagem_erro("Informe dados válidos para a turma.", "turmas")

    conexao = conectar()
    cursor = conexao.cursor()
    try:
        cursor.execute(
            """
            UPDATE turmas SET nome = %s, ano_letivo = %s, professor_id = %s
            WHERE id = %s
            """,
            (nome, ano, professor_id, turma_id)
        )
        conexao.commit()
        flash("Turma atualizada!", "sucesso")
    except Exception:
        current_app.logger.exception("Falha ao executar a operacao em %s", request.path)
        conexao.rollback()
        flash("Não foi possível editar a turma.", "erro")
    finally:
        cursor.close()
        conexao.close()
    return voltar_admin("turmas")


# =====================================================
# MATÉRIAS E ATRIBUIÇÕES
# =====================================================

@app.route("/admin/materias/cadastrar", methods=["POST"])
def cadastrar_materia():
    if not administrador_logado():
        return redirect(url_for("login"))

    nome = request.form.get("nome", "").strip()
    descricao = request.form.get("descricao", "").strip() or None

    if not nome:
        return mensagem_erro("Informe o nome da matéria.", "materias")

    try:
        executar_consulta(
            "INSERT INTO materias (nome, descricao) VALUES (%s, %s)",
            (nome, descricao)
        )
        flash("Matéria cadastrada!", "sucesso")
    except Exception:
        current_app.logger.exception("Falha ao executar a operacao em %s", request.path)
        flash("Não foi possível cadastrar a matéria.", "erro")
    return voltar_admin("materias")


@app.route("/admin/materias/<int:materia_id>/editar", methods=["POST"])
def editar_materia(materia_id):
    if not administrador_logado():
        return redirect(url_for("login"))

    nome = request.form.get("nome", "").strip()
    descricao = request.form.get("descricao", "").strip() or None

    if not nome:
        return mensagem_erro("Informe o nome da matéria.", "materias")

    try:
        executar_consulta(
            "UPDATE materias SET nome = %s, descricao = %s WHERE id = %s",
            (nome, descricao, materia_id)
        )
        flash("Matéria atualizada!", "sucesso")
    except Exception:
        current_app.logger.exception(
            "Erro ao atualizar materia. materia_id=%s", materia_id
        )
        flash("Não foi possível editar a matéria. Confira o terminal do VS Code.", "erro")
    return voltar_admin("materias")


@app.route("/admin/atribuicoes/cadastrar", methods=["POST"])
def cadastrar_atribuicao():
    if not administrador_logado():
        return redirect(url_for("login"))

    turma_id = validar_id(request.form.get("turma_id"))
    materia_id = validar_id(request.form.get("materia_id"))
    professor_id = request.form.get("professor_id", "").strip() or None

    if not turma_id or not materia_id:
        return mensagem_erro("Selecione uma turma e uma matéria.", "materias")

    try:
        executar_consulta(
            """
            INSERT INTO turma_materias (turma_id, materia_id, professor_id)
            VALUES (%s, %s, %s)
            """,
            (turma_id, materia_id, professor_id)
        )
        flash("Atribuição cadastrada!", "sucesso")
    except Exception:
        current_app.logger.exception("Falha ao executar a operacao em %s", request.path)
        flash("Não foi possível realizar a atribuição. Verifique se ela já existe.", "erro")
    return voltar_admin("materias")


# =====================================================
# MATRÍCULAS
# =====================================================

@app.route("/admin/matriculas/cadastrar", methods=["POST"])
def cadastrar_matricula():
    if not administrador_logado():
        return redirect(url_for("login"))

    aluno_id = validar_id(request.form.get("aluno_id"))
    turma_id = validar_id(request.form.get("turma_id"))

    if not aluno_id or not turma_id:
        return mensagem_erro("Selecione um aluno e uma turma.", "turmas")

    try:
        executar_consulta(
            "INSERT INTO alunos_turmas (aluno_id, turma_id) VALUES (%s, %s)",
            (aluno_id, turma_id)
        )
        flash("Aluno matriculado!", "sucesso")
    except Exception:
        current_app.logger.exception("Falha ao executar a operacao em %s", request.path)
        flash("Não foi possível matricular. O aluno pode já estar vinculado a uma turma.", "erro")
    return voltar_admin("turmas")


@app.route("/admin/matriculas/<int:matricula_id>/remover", methods=["POST"])
def remover_matricula(matricula_id):
    if not administrador_logado():
        return redirect(url_for("login"))

    try:
        executar_consulta(
            "DELETE FROM alunos_turmas WHERE id = %s",
            (matricula_id,)
        )
        flash("Matrícula removida!", "sucesso")
    except Exception:
        current_app.logger.exception("Falha ao executar a operacao em %s", request.path)
        flash("Não foi possível remover a matrícula.", "erro")
    return voltar_admin("turmas")


# =====================================================
# ESPORTE - ESPAÇOS ESPORTIVOS
# =====================================================

@app.route("/admin/esporte/espacos/cadastrar", methods=["POST"])
def cadastrar_espaco():
    if not administrador_logado():
        return redirect(url_for("login"))

    nome = request.form.get("nome", "").strip()
    tipo = request.form.get("tipo", "").strip()
    descricao = request.form.get("descricao", "").strip() or None
    capacidade = validar_id(request.form.get("capacidade"))

    if not nome or not tipo:
        return mensagem_erro("Informe o nome e o tipo do espaço.", "esporte")

    try:
        executar_consulta(
            """
            INSERT INTO espacos_esportivos
                (nome, tipo, descricao, capacidade, ativo)
            VALUES (%s, %s, %s, %s, TRUE)
            """,
            (nome, tipo, descricao, capacidade)
        )
        flash("Espaço esportivo cadastrado!", "sucesso")
    except Exception:
        current_app.logger.exception("Falha ao executar a operacao em %s", request.path)
        flash("Não foi possível cadastrar o espaço.", "erro")
    return voltar_admin("esporte")


@app.route("/admin/esporte/espacos/<int:espaco_id>/editar", methods=["POST"])
def editar_espaco(espaco_id):
    if not administrador_logado():
        return redirect(url_for("login"))

    nome = request.form.get("nome", "").strip()
    tipo = request.form.get("tipo", "").strip()
    descricao = request.form.get("descricao", "").strip() or None
    capacidade = validar_id(request.form.get("capacidade"))

    try:
        executar_consulta(
            """
            UPDATE espacos_esportivos
            SET nome = %s, tipo = %s, descricao = %s, capacidade = %s
            WHERE id = %s
            """,
            (nome, tipo, descricao, capacidade, espaco_id)
        )
        flash("Espaço atualizado!", "sucesso")
    except Exception:
        current_app.logger.exception("Falha ao executar a operacao em %s", request.path)
        flash("Não foi possível editar o espaço.", "erro")
    return voltar_admin("esporte")


@app.route("/admin/esporte/espacos/<int:espaco_id>/situacao", methods=["POST"])
def situacao_espaco(espaco_id):
    if not administrador_logado():
        return redirect(url_for("login"))

    try:
        executar_consulta(
            "UPDATE espacos_esportivos SET ativo = NOT ativo WHERE id = %s",
            (espaco_id,)
        )
        flash("Situação do espaço atualizada!", "sucesso")
    except Exception:
        current_app.logger.exception("Falha ao executar a operacao em %s", request.path)
        flash("Não foi possível alterar o espaço.", "erro")
    return voltar_admin("esporte")

# =====================================================
# ESPORTE - EVENTOS CADASTRADOS PELO ADMINISTRADOR
# =====================================================

@app.route("/admin/esporte/eventos/cadastrar", methods=["POST"])
def cadastrar_evento_esportivo_admin():

    if not administrador_logado():
        return redirect(url_for("login"))

    titulo = request.form.get("titulo", "").strip()
    descricao = request.form.get("descricao", "").strip() or None
    data_evento = request.form.get("data_evento", "").strip()
    horario = request.form.get("horario", "").strip() or None
    local = request.form.get("local", "").strip()

    if not titulo or not data_evento or not local:
        flash("Preencha o título, a data e o local do evento.", "erro")
        return voltar_admin("esporte")

    try:
        data_validada = date.fromisoformat(data_evento)

        if data_validada < date.today():
            flash("A data do evento não pode estar no passado.", "erro")
            return voltar_admin("esporte")

        if horario:
            horario_validacao.fromisoformat(horario)

        executar_consulta(
            """
            INSERT INTO eventos_esportivos (
                professor_id,
                titulo,
                descricao,
                data_evento,
                horario,
                local,
                ativo
            )
            VALUES (%s, %s, %s, %s, %s, %s, TRUE)
            """,
            (
                session["usuario_id"],
                titulo,
                descricao,
                data_evento,
                horario,
                local
            )
        )

        flash("Evento esportivo cadastrado com sucesso!", "sucesso")

    except ValueError:
        flash("Informe uma data ou horário válido.", "erro")

    except Exception:
        current_app.logger.exception(
            "Erro ao cadastrar evento esportivo pelo administrador"
        )
        flash("Não foi possível cadastrar o evento esportivo.", "erro")

    return voltar_admin("esporte")

# =====================================================
# AVISOS
# =====================================================


@app.route("/admin/avisos/cadastrar", methods=["POST"])
def cadastrar_aviso():

    if not administrador_logado():
        return redirect(url_for("login"))

    titulo = request.form.get("titulo", "").strip()
    mensagem = request.form.get("mensagem", "").strip()
    publico = request.form.get("publico", "").strip()
    area = request.form.get("area", "").strip()

    publicos_validos = {"aluno", "professor", "todos"}
    areas_validas = {
        "geral", "esporte", "cultura", "biblioteca",
        "cantina", "ciencia", "ensino"
    }

    if (
        not titulo
        or not mensagem
        or publico not in publicos_validos
        or area not in areas_validas
    ):
        flash("Preencha os dados do aviso corretamente.", "erro")
        return voltar_admin("avisos")

    imagem = request.files.get("imagem")
    imagem_url = None

    try:
        if imagem and imagem.filename:

            nome_original = secure_filename(imagem.filename)

            if "." not in nome_original:
                flash("Arquivo de imagem inválido.", "erro")
                return voltar_admin("avisos")

            extensao = nome_original.rsplit(".", 1)[1].lower()

            if extensao not in EXTENSOES_IMAGEM:
                flash("Use uma imagem PNG, JPG, JPEG ou WEBP.", "erro")
                return voltar_admin("avisos")

            pasta_upload = app.config["UPLOAD_FOLDER"]
            os.makedirs(pasta_upload, exist_ok=True)

            nome_arquivo = f"{uuid4().hex}.{extensao}"
            caminho = os.path.join(pasta_upload, nome_arquivo)

            imagem.save(caminho)

            imagem_url = f"uploads/avisos/{nome_arquivo}"

        executar_consulta(
            """
            INSERT INTO avisos (
                autor_id,
                titulo,
                mensagem,
                publico,
                area,
                imagem_url
            )
            VALUES (%s, %s, %s, %s, %s, %s)
            """,
            (
                session["usuario_id"],
                titulo,
                mensagem,
                publico,
                area,
                imagem_url
            )
        )

        flash("Aviso publicado com sucesso!", "sucesso")

    except Exception:
        current_app.logger.exception(
            "Erro ao publicar aviso com imagem."
        )
        flash(
            "Não foi possível publicar o aviso. Confira o terminal.",
            "erro"
        )

    return voltar_admin("avisos")

@app.route("/admin/avisos/<int:aviso_id>/editar", methods=["POST"])
def editar_aviso(aviso_id):
    if not administrador_logado():
        return redirect(url_for("login"))

    titulo = request.form.get("titulo", "").strip()
    mensagem = request.form.get("mensagem", "").strip()
    publico = request.form.get("publico", "").strip()
    area = request.form.get("area", "").strip()

    try:
        executar_consulta(
            """
            UPDATE avisos SET titulo = %s, mensagem = %s,
                publico = %s, area = %s
            WHERE id = %s
            """,
            (titulo, mensagem, publico, area, aviso_id)
        )
        flash("Aviso atualizado!", "sucesso")
    except Exception:
        current_app.logger.exception("Falha ao executar a operacao em %s", request.path)
        flash("Não foi possível editar o aviso.", "erro")
    return voltar_admin("avisos")


@app.route("/admin/avisos/<int:aviso_id>/excluir", methods=["POST"])
def excluir_aviso(aviso_id):
    if not administrador_logado():
        return redirect(url_for("login"))

    try:
        executar_consulta("DELETE FROM avisos WHERE id = %s", (aviso_id,))
        flash("Aviso excluído!", "sucesso")
    except Exception:
        current_app.logger.exception("Falha ao executar a operacao em %s", request.path)
        flash("Não foi possível excluir o aviso.", "erro")
    return voltar_admin("avisos")


# =====================================================
# BIBLIOTECA - LIVROS
# =====================================================

@app.route("/admin/biblioteca/livros/cadastrar", methods=["POST"])
def cadastrar_livro():
    if not administrador_logado():
        return redirect(url_for("login"))

    titulo = request.form.get("titulo", "").strip()
    autor = request.form.get("autor", "").strip() or None
    categoria = request.form.get("categoria", "").strip() or None
    isbn = request.form.get("isbn", "").strip() or None
    quantidade = validar_id(request.form.get("quantidade"))

    if not titulo or quantidade is None or quantidade < 0:
        return mensagem_erro("Informe título e quantidade válida.", "biblioteca")

    try:
        executar_consulta(
            """
            INSERT INTO livros (titulo, autor, categoria, isbn, quantidade, disponiveis)
            VALUES (%s, %s, %s, %s, %s, %s)
            """,
            (titulo, autor, categoria, isbn, quantidade, quantidade)
        )
        flash("Livro cadastrado!", "sucesso")
    except Exception:
        current_app.logger.exception("Falha ao executar a operacao em %s", request.path)
        flash("Não foi possível cadastrar o livro. Verifique se o ISBN já existe.", "erro")
    return voltar_admin("biblioteca")


@app.route("/admin/biblioteca/livros/<int:livro_id>/editar", methods=["POST"])
def editar_livro(livro_id):
    if not administrador_logado():
        return redirect(url_for("login"))

    titulo = request.form.get("titulo", "").strip()
    autor = request.form.get("autor", "").strip() or None
    categoria = request.form.get("categoria", "").strip() or None
    isbn = request.form.get("isbn", "").strip() or None
    quantidade = validar_id(request.form.get("quantidade"))

    if not titulo or quantidade is None or quantidade < 0:
        return mensagem_erro("Informe título e quantidade válida.", "biblioteca")

    try:
        executar_consulta(
            """
            UPDATE livros SET titulo = %s, autor = %s, categoria = %s,
                isbn = %s, disponiveis = GREATEST(0, %s -
                (SELECT COUNT(*) FROM emprestimos WHERE livro_id = %s
                 AND status = 'emprestado'))
            WHERE id = %s
            """,
            (titulo, autor, categoria, isbn, quantidade, livro_id, livro_id)
        )
        executar_consulta(
            "UPDATE livros SET quantidade = %s WHERE id = %s",
            (quantidade, livro_id)
        )
        flash("Livro atualizado!", "sucesso")
    except Exception:
        current_app.logger.exception("Falha ao executar a operacao em %s", request.path)
        flash("Não foi possível editar o livro.", "erro")
    return voltar_admin("biblioteca")


@app.route("/admin/biblioteca/emprestimos/cadastrar", methods=["POST"])
def cadastrar_emprestimo():
    if not administrador_logado():
        return redirect(url_for("login"))

    livro_id = validar_id(request.form.get("livro_id"))
    aluno_id = validar_id(request.form.get("aluno_id"))
    data_prevista = request.form.get("data_devolucao_prevista", "").strip()
    data_emprestimo = request.form.get("data_emprestimo", "").strip()

    if not livro_id or not aluno_id or not data_prevista or not data_emprestimo:
        return mensagem_erro("Preencha os dados do empréstimo.", "biblioteca")

    conexao = conectar()
    cursor = conexao.cursor(dictionary=True)
    try:
        cursor.execute(
            "SELECT disponiveis FROM livros WHERE id = %s FOR UPDATE",
            (livro_id,)
        )
        livro = cursor.fetchone()

        if not livro or (livro["disponiveis"] or 0) <= 0:
            conexao.rollback()
            return mensagem_erro("Não há exemplares disponíveis desse livro.", "biblioteca")

        cursor.execute(
            """
            INSERT INTO emprestimos
                (livro_id, aluno_id, data_emprestimo,
                 data_devolucao_prevista, status)
            VALUES (%s, %s, %s, %s, 'emprestado')
            """,
            (livro_id, aluno_id, data_emprestimo, data_prevista)
        )
        cursor.execute(
            "UPDATE livros SET disponiveis = disponiveis - 1 WHERE id = %s",
            (livro_id,)
        )
        conexao.commit()
        flash("Empréstimo registrado!", "sucesso")
    except Exception:
        current_app.logger.exception("Falha ao executar a operacao em %s", request.path)
        conexao.rollback()
        flash("Não foi possível registrar o empréstimo.", "erro")
    finally:
        cursor.close()
        conexao.close()
    return voltar_admin("biblioteca")


@app.route("/admin/biblioteca/emprestimos/<int:emprestimo_id>/devolver", methods=["POST"])
def devolver_emprestimo(emprestimo_id):
    if not administrador_logado():
        return redirect(url_for("login"))

    conexao = conectar()
    cursor = conexao.cursor(dictionary=True)
    try:
        cursor.execute(
            "SELECT livro_id, status FROM emprestimos WHERE id = %s",
            (emprestimo_id,)
        )
        emprestimo = cursor.fetchone()

        if not emprestimo:
            flash("Empréstimo não encontrado.", "erro")
        elif emprestimo["status"] != "devolvido":
            cursor.execute(
                """
                UPDATE emprestimos
                SET status = 'devolvido', data_devolucao = CURDATE()
                WHERE id = %s
                """,
                (emprestimo_id,)
            )
            cursor.execute(
                "UPDATE livros SET disponiveis = disponiveis + 1 WHERE id = %s",
                (emprestimo["livro_id"],)
            )
            conexao.commit()
            flash("Devolução registrada!", "sucesso")
    except Exception:
        current_app.logger.exception("Falha ao executar a operacao em %s", request.path)
        conexao.rollback()
        flash("Não foi possível registrar a devolução.", "erro")
    finally:
        cursor.close()
        conexao.close()
    return voltar_admin("biblioteca")


# =====================================================
# CANTINA - CARDÁPIO FIXO DE SEGUNDA A SEXTA
# =====================================================

@app.route("/admin/cantina/cardapio/salvar", methods=["POST"])
def salvar_cardapio_semanal():
    if not administrador_logado():
        return redirect(url_for("login"))

    acao = request.form.get("acao", "rascunho").strip().lower()
    if acao not in {"rascunho", "publicar"}:
        return mensagem_erro("Ação inválida para o cardápio.", "cantina")

    dias_validos = ["segunda", "terca", "quarta", "quinta", "sexta"]
    conexao = None
    cursor = None
    try:
        conexao = conectar()
        cursor = conexao.cursor()
        publicado = 1 if acao == "publicar" else 0

        for dia in dias_validos:
            descricao = request.form.get("cardapio_" + dia, "").strip()

            if not descricao:
                cursor.execute(
                    "DELETE FROM cardapio_cantina WHERE dia_semana = %s",
                    (dia,)
                )
                continue

            cursor.execute(
                """
                INSERT INTO cardapio_cantina
                    (dia_semana, descricao, publicado, atualizado_por)
                VALUES (%s, %s, %s, %s)
                ON DUPLICATE KEY UPDATE
                    descricao = VALUES(descricao),
                    publicado = VALUES(publicado),
                    atualizado_por = VALUES(atualizado_por),
                    atualizado_em = CURRENT_TIMESTAMP
                """,
                (dia, descricao, publicado, session["usuario_id"])
            )

        conexao.commit()
        if acao == "publicar":
            flash("Cardápio fixo publicado para os alunos!", "sucesso")
        else:
            flash("Rascunho do cardápio salvo. Ainda não está visível para os alunos.", "sucesso")

    except Exception:
        if conexao:
            conexao.rollback()
        current_app.logger.exception("Erro ao salvar o cardápio fixo da cantina")
        flash("Não foi possível salvar o cardápio. Confira o terminal.", "erro")
    finally:
        if cursor:
            cursor.close()
        if conexao:
            conexao.close()

    return voltar_admin("cantina")

# =====================================================
# CULTURA - CADASTRAR EVENTOS CULTURAIS
# =====================================================

@app.route("/admin/cultura/eventos/cadastrar", methods=["POST"])
def cadastrar_evento_cultural():

    if not administrador_logado():
        return redirect(url_for("login"))

    titulo = request.form.get("titulo", "").strip()
    tipo = request.form.get("tipo", "").strip()
    descricao = request.form.get("descricao", "").strip() or None
    data_evento = request.form.get("data_evento", "").strip()
    horario = request.form.get("horario", "").strip() or None
    local = request.form.get("local", "").strip()

    tipos_validos = {
        "oficina",
        "show de talentos",
        "apresentação",
        "festival",
        "outro"
    }

    if (
        not titulo
        or tipo not in tipos_validos
        or not data_evento
        or not local
    ):
        flash("Preencha os dados do evento cultural corretamente.", "erro")
        return voltar_admin("cultura")

    imagem = request.files.get("imagem")
    imagem_url = None

    try:
        data_validada = date.fromisoformat(data_evento)

        if data_validada < date.today():
            flash("A data do evento não pode estar no passado.", "erro")
            return voltar_admin("cultura")

        if horario:
            horario_validacao.fromisoformat(horario)

        if imagem and imagem.filename:

            nome_original = secure_filename(imagem.filename)

            if "." not in nome_original:
                flash("Arquivo de imagem inválido.", "erro")
                return voltar_admin("cultura")

            extensao = nome_original.rsplit(".", 1)[1].lower()

            if extensao not in EXTENSOES_IMAGEM:
                flash("Use uma imagem PNG, JPG, JPEG ou WEBP.", "erro")
                return voltar_admin("cultura")

            pasta_upload = os.path.join(
                app.static_folder,
                "uploads",
                "eventos_culturais"
            )

            os.makedirs(pasta_upload, exist_ok=True)

            nome_arquivo = f"{uuid4().hex}.{extensao}"
            caminho = os.path.join(pasta_upload, nome_arquivo)

            imagem.save(caminho)

            imagem_url = f"uploads/eventos_culturais/{nome_arquivo}"

        executar_consulta(
            """
            INSERT INTO eventos_culturais (
                titulo,
                tipo,
                descricao,
                data_evento,
                horario,
                local,
                criado_por,
                imagem_url
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                titulo,
                tipo,
                descricao,
                data_evento,
                horario,
                local,
                session["usuario_id"],
                imagem_url
            )
        )

        flash("Evento cultural cadastrado com sucesso!", "sucesso")

    except ValueError:
        flash("Informe uma data ou horário válido.", "erro")

    except Exception:
        current_app.logger.exception(
            "Erro ao cadastrar evento cultural"
        )
        flash("Não foi possível cadastrar o evento cultural.", "erro")

    return voltar_admin("cultura")

# =====================================================
# CULTURA - DESATIVAR EVENTO
# =====================================================

@app.route(
    "/admin/cultura/eventos/<int:evento_id>/desativar",
    methods=["POST"]
)
def desativar_evento_cultural(evento_id):

    if not administrador_logado():
        return redirect(url_for("login"))

    executar_consulta(
        """
        UPDATE eventos_culturais
        SET ativo = FALSE
        WHERE id = %s
        """,
        (evento_id,)
    )

    flash("Evento cultural desativado.", "sucesso")
    return voltar_admin("cultura")

# =====================================================
# CIÊNCIA - PROJETOS
# =====================================================

@app.route("/admin/ciencia/projetos/cadastrar", methods=["POST"])
def cadastrar_projeto():
    if not administrador_logado():
        return redirect(url_for("login"))

    titulo = request.form.get("titulo", "").strip()
    descricao = request.form.get("descricao", "").strip() or None
    turma_id = request.form.get("turma_id", "").strip() or None

    if not titulo:
        return mensagem_erro("Informe o título do projeto.", "ciencia")

    imagem = request.files.get("imagem")
    imagem_url = None

    try:
        if imagem and imagem.filename:

            nome_original = secure_filename(imagem.filename)

            if "." not in nome_original:
                flash("Arquivo de imagem inválido.", "erro")
                return voltar_admin("ciencia")

            extensao = nome_original.rsplit(".", 1)[1].lower()

            if extensao not in EXTENSOES_IMAGEM:
                flash("Use uma imagem PNG, JPG, JPEG ou WEBP.", "erro")
                return voltar_admin("ciencia")

            pasta_upload = os.path.join(
                app.static_folder,
                "uploads",
                "projetos_ciencia"
            )

            os.makedirs(pasta_upload, exist_ok=True)

            nome_arquivo = f"{uuid4().hex}.{extensao}"
            caminho = os.path.join(pasta_upload, nome_arquivo)

            imagem.save(caminho)

            imagem_url = f"uploads/projetos_ciencia/{nome_arquivo}"

        executar_consulta(
            """
            INSERT INTO projetos_ciencia (
                autor_id,
                turma_id,
                titulo,
                descricao,
                status,
                imagem_url
            )
            VALUES (%s, %s, %s, %s, 'em_andamento', %s)
            """,
            (
                session["usuario_id"],
                turma_id,
                titulo,
                descricao,
                imagem_url
            )
        )

        flash("Projeto científico cadastrado!", "sucesso")

    except Exception:
        current_app.logger.exception(
            "Erro ao cadastrar projeto científico."
        )
        flash("Não foi possível cadastrar o projeto.", "erro")

    return voltar_admin("ciencia")



@app.route("/admin/ciencia/projetos/<int:projeto_id>/editar", methods=["POST"])
def editar_projeto(projeto_id):
    if not administrador_logado():
        return redirect(url_for("login"))

    titulo = request.form.get("titulo", "").strip()
    descricao = request.form.get("descricao", "").strip() or None
    status = request.form.get("status", "").strip()

    if not titulo:
        return mensagem_erro("Informe o título do projeto.", "ciencia")

    if status not in ["em_andamento", "concluido"]:
        return mensagem_erro("Status inválido.", "ciencia")

    imagem = request.files.get("imagem")
    imagem_url = None

    try:
        if imagem and imagem.filename:
            nome_original = secure_filename(imagem.filename)

            if "." not in nome_original:
                flash("Arquivo de imagem inválido.", "erro")
                return voltar_admin("ciencia")

            extensao = nome_original.rsplit(".", 1)[1].lower()

            if extensao not in EXTENSOES_IMAGEM:
                flash("Use uma imagem PNG, JPG, JPEG ou WEBP.", "erro")
                return voltar_admin("ciencia")

            pasta_upload = os.path.join(
                app.static_folder,
                "uploads",
                "projetos_ciencia"
            )

            os.makedirs(pasta_upload, exist_ok=True)

            nome_arquivo = f"{uuid4().hex}.{extensao}"
            caminho = os.path.join(pasta_upload, nome_arquivo)
            imagem.save(caminho)

            imagem_url = f"uploads/projetos_ciencia/{nome_arquivo}"

            executar_consulta(
                """
                UPDATE projetos_ciencia
                SET titulo = %s,
                    descricao = %s,
                    status = %s,
                    imagem_url = %s
                WHERE id = %s
                """,
                (titulo, descricao, status, imagem_url, projeto_id)
            )

        else:
            executar_consulta(
                """
                UPDATE projetos_ciencia
                SET titulo = %s,
                    descricao = %s,
                    status = %s
                WHERE id = %s
                """,
                (titulo, descricao, status, projeto_id)
            )

        flash("Projeto atualizado com sucesso!", "sucesso")

    except Exception:
        current_app.logger.exception("Erro ao editar projeto científico.")
        flash("Não foi possível editar o projeto.", "erro")

    return voltar_admin("ciencia")

# =====================================================
# CULTURA - PUBLICAÇÕES
# =====================================================

@app.route("/admin/cultura/publicacoes/cadastrar", methods=["POST"])
def cadastrar_publicacao():
    if not administrador_logado():
        return redirect(url_for("login"))

    titulo = request.form.get("titulo", "").strip()
    descricao = request.form.get("descricao", "").strip() or None
    tipo = request.form.get("tipo", "outro").strip()
    arquivo_url = request.form.get("arquivo_url", "").strip() or None

    tipos_validos = ["arte", "musica", "literatura", "fotografia", "outro"]

    if not titulo or tipo not in tipos_validos:
        return mensagem_erro("Informe título e tipo válidos.", "cultura")

    try:
        executar_consulta(
            """
            INSERT INTO publicacoes_culturais
                (autor_id, titulo, descricao, tipo, arquivo_url)
            VALUES (%s, %s, %s, %s, %s)
            """,
            (session["usuario_id"], titulo, descricao, tipo, arquivo_url)
        )
        flash("Publicação cultural cadastrada!", "sucesso")
    except Exception:
        current_app.logger.exception("Falha ao executar a operacao em %s", request.path)
        flash("Não foi possível cadastrar a publicação.", "erro")
    return voltar_admin("cultura")


@app.route("/admin/cultura/publicacoes/<int:publicacao_id>/editar", methods=["POST"])
def editar_publicacao(publicacao_id):
    if not administrador_logado():
        return redirect(url_for("login"))

    titulo = request.form.get("titulo", "").strip()
    descricao = request.form.get("descricao", "").strip() or None
    tipo = request.form.get("tipo", "outro").strip()
    arquivo_url = request.form.get("arquivo_url", "").strip() or None

    if tipo not in ["arte", "musica", "literatura", "fotografia", "outro"]:
        return mensagem_erro("Tipo de publicação inválido.", "cultura")

    try:
        executar_consulta(
            """
            UPDATE publicacoes_culturais
            SET titulo = %s, descricao = %s, tipo = %s, arquivo_url = %s
            WHERE id = %s
            """,
            (titulo, descricao, tipo, arquivo_url, publicacao_id)
        )
        flash("Publicação atualizada!", "sucesso")
    except Exception:
        current_app.logger.exception("Falha ao executar a operacao em %s", request.path)
        flash("Não foi possível editar a publicação.", "erro")
    return voltar_admin("cultura")


@app.route("/admin/cultura/publicacoes/<int:publicacao_id>/excluir", methods=["POST"])
def excluir_publicacao(publicacao_id):
    if not administrador_logado():
        return redirect(url_for("login"))

    try:
        executar_consulta(
            "DELETE FROM publicacoes_culturais WHERE id = %s",
            (publicacao_id,)
        )
        flash("Publicação excluída!", "sucesso")
    except Exception:
        current_app.logger.exception("Falha ao executar a operacao em %s", request.path)
        flash("Não foi possível excluir a publicação.", "erro")
    return voltar_admin("cultura")


# =====================================================
# AGENDAMENTOS
# =====================================================

@app.route("/admin/agendamentos/<int:agendamento_id>/status", methods=["POST"])
def atualizar_status_agendamento(agendamento_id):
    if not administrador_logado():
        return redirect(url_for("login"))

    status = request.form.get("status", "").strip()

    if status not in ["pendente", "aprovado", "recusado", "cancelado"]:
        return mensagem_erro("Status de agendamento inválido.", "agendamentos")

    try:
        executar_consulta(
            "UPDATE agendamentos SET status = %s WHERE id = %s "
            "AND usuario_id IN (SELECT id FROM usuarios WHERE tipo = 'professor')",
            (status, agendamento_id)
        )
        flash("Status do agendamento atualizado!", "sucesso")
    except Exception:
        current_app.logger.exception("Falha ao executar a operacao em %s", request.path)
        flash("Não foi possível atualizar o agendamento.", "erro")
    return voltar_admin("agendamentos")

# =====================================================
# PROFESSOR - SOLICITAR AGENDAMENTO
# =====================================================

@app.route("/professor/agendamentos/cadastrar", methods=["POST"])
def professor_cadastrar_agendamento():
    if not professor_logado():
        flash("Sua sessão expirou. Entre novamente para continuar.", "erro")
        return redirect(url_for("login", perfil="professor"))

    titulo = request.form.get("titulo", "").strip()
    descricao = request.form.get("descricao", "").strip() or None
    local = request.form.get("local", "").strip()
    data_agendamento = request.form.get("data_agendamento", "").strip()
    horario_inicio = request.form.get("horario_inicio", "").strip()
    horario_fim = request.form.get("horario_fim", "").strip()

    if not all([titulo, local, data_agendamento, horario_inicio, horario_fim]):
        flash("Preencha título, local, data e horários.", "erro")
        return redirect(url_for("painel_professor") + "#agendamentos")

    conexao = None
    cursor = None

    try:
        from datetime import date, datetime

        data_obj = date.fromisoformat(data_agendamento)
        inicio_obj = datetime.strptime(horario_inicio, "%H:%M").time()
        fim_obj = datetime.strptime(horario_fim, "%H:%M").time()

        if data_obj < date.today():
            flash("Escolha uma data de hoje ou futura.", "erro")
            return redirect(url_for("painel_professor") + "#agendamentos")

        if fim_obj <= inicio_obj:
            flash("O horário final precisa ser depois do horário inicial.", "erro")
            return redirect(url_for("painel_professor") + "#agendamentos")

        conexao = conectar()
        cursor = conexao.cursor(dictionary=True)

        cursor.execute(
            """
            INSERT INTO agendamentos
            (usuario_id, titulo, descricao, local, data_agendamento,
             horario_inicio, horario_fim, status)
            VALUES (%s, %s, %s, %s, %s, %s, %s, 'pendente')
            """,
            (
                session["usuario_id"],
                titulo,
                descricao,
                local,
                data_obj,
                inicio_obj,
                fim_obj
            )
        )

        agendamento_id = cursor.lastrowid
        conexao.commit()

        cursor.execute(
            """
            SELECT id, usuario_id, titulo, status
            FROM agendamentos
            WHERE id = %s
            """,
            (agendamento_id,)
        )

        registro = cursor.fetchone()

        if not registro:
            raise Exception("O registro não foi encontrado após a gravação.")

        current_app.logger.info(
            "Agendamento %s cadastrado pelo professor %s.",
            agendamento_id,
            session["usuario_id"]
        )

        flash("Solicitação enviada com sucesso! Aguarde a aprovação do administrador.", "sucesso")

    except Exception:
        if conexao:
            conexao.rollback()

        current_app.logger.exception("ERRO AO CADASTRAR AGENDAMENTO")
        flash("Erro ao salvar agendamento. Confira a mensagem de erro no terminal do VS Code.", "erro")

    finally:
        if cursor:
            cursor.close()
        if conexao:
            conexao.close()

    return redirect(url_for("painel_professor") + "#agendamentos")


# =====================================================
# ALUNO - SOLICITAR AGENDAMENTO
# =====================================================

@app.route("/aluno/agendamentos/cadastrar", methods=["POST"])
def aluno_cadastrar_agendamento():
    # O aluno nao possui permissao para criar agendamentos nesta plataforma.
    if not aluno_logado():
        return redirect(url_for("login"))

    flash("A área do aluno não permite criar agendamentos.", "erro")
    return redirect(url_for("painel_aluno"))


# =====================================================
# SAIR
# =====================================================

@app.route("/admin/biblioteca/sugestoes/<int:sugestao_id>/analisar", methods=["POST"])
def analisar_sugestao_livro(sugestao_id):
    if not administrador_logado():
        return redirect(url_for("login"))
    try:
        executar_consulta(
            "UPDATE sugestoes_livros SET analisada = 1 WHERE id = %s",
            (sugestao_id,)
        )
        flash("Sugestão de livro marcada como analisada.", "sucesso")
    except Exception as erro:
        current_app.logger.exception("Falha ao executar a operacao em %s", request.path)
        print("Erro ao analisar sugestão de livro:", erro)
        flash("Não foi possível atualizar a sugestão de livro.", "erro")
    return redirect(url_for("painel_administrador") + "#biblioteca")


@app.route("/admin/cantina/sugestoes/<int:sugestao_id>/analisar", methods=["POST"])
def analisar_sugestao_cantina(sugestao_id):
    if not administrador_logado():
        return redirect(url_for("login"))
    try:
        executar_consulta(
            "UPDATE sugestoes_cantina SET analisada = 1 WHERE id = %s",
            (sugestao_id,)
        )
        flash("Sugestão da cantina marcada como analisada.", "sucesso")
    except Exception as erro:
        current_app.logger.exception("Falha ao executar a operacao em %s", request.path)
        print("Erro ao analisar sugestão da cantina:", erro)
        flash("Não foi possível atualizar a sugestão da cantina.", "erro")
    return redirect(url_for("painel_administrador") + "#cantina")


@app.route("/sair")
def sair():
    session.clear()
    return redirect(url_for("inicio"))

@app.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("inicio"))
# =====================================================
# SUGESTÃO PARA A CANTINA
# =====================================================

@app.route("/aluno/cantina/sugerir", methods=["POST"])
def sugerir_cantina():
    if not aluno_logado():
        return redirect(url_for("login"))

    mensagem = request.form.get("mensagem", "").strip()

    if not mensagem:
        flash("Digite sua sugestão antes de enviar.", "erro")
        return redirect(url_for("painel_aluno") + "#cantina")

    try:
        executar_consulta(
            """
            INSERT INTO sugestoes_cantina (aluno_id, mensagem)
            VALUES (%s, %s)
            """,
            (session["usuario_id"], mensagem)
        )

        flash("Sua sugestão foi enviada com sucesso!", "sucesso")

    except Exception as erro:
        current_app.logger.exception("Falha ao executar a operacao em %s", request.path)
        print("Erro ao salvar sugestão da cantina:", erro)
        flash("Não foi possível enviar sua sugestão.", "erro")

    return redirect(url_for("painel_aluno") + "#cantina")

# =====================================================
# SUGESTÃO DE LIVROS - BIBLIOTECA
# =====================================================

@app.route("/aluno/biblioteca/sugerir", methods=["POST"])
def sugerir_livro():
    if not aluno_logado():
        return redirect(url_for("login"))

    titulo = request.form.get("titulo_livro", "").strip()
    autor = request.form.get("autor", "").strip() or None
    justificativa = request.form.get("justificativa", "").strip() or None

    if not titulo:
        flash("Informe o título do livro.", "erro")
        return redirect(url_for("painel_aluno") + "#biblioteca")

    try:
        executar_consulta(
            """
            INSERT INTO sugestoes_livros
                (aluno_id, titulo_livro, autor, justificativa)
            VALUES (%s, %s, %s, %s)
            """,
            (
                session["usuario_id"],
                titulo,
                autor,
                justificativa
            )
        )

        flash("Sua sugestão de livro foi enviada!", "sucesso")

    except Exception as erro:
        current_app.logger.exception("Falha ao executar a operacao em %s", request.path)
        print("Erro ao salvar sugestão de livro:", erro)
        flash("Não foi possível enviar sua sugestão.", "erro")

    return redirect(url_for("painel_aluno") + "#biblioteca")
# =====================================================
# ESPORTE - REGISTRAR DESEMPENHO DO ALUNO
# =====================================================

@app.route("/professor/esporte/desempenho/cadastrar", methods=["POST"])
def cadastrar_desempenho_esportivo():

    if not professor_logado():
        return redirect(url_for("login"))
    if not professor_educacao_fisica_logado():
        flash("Acesso permitido somente a professores de Educação Física.", "erro")
        return redirect(url_for("painel_professor"))

    aluno_id = request.form.get("aluno_id", "").strip()
    modalidade = request.form.get("modalidade", "").strip()
    atividade = request.form.get("atividade", "").strip()
    resultado = request.form.get("resultado", "").strip() or None
    observacoes = request.form.get("observacoes", "").strip() or None
    data_registro = request.form.get("data_registro", "").strip()

    if not all([aluno_id, modalidade, atividade, data_registro]):
        flash("Preencha os campos obrigatórios do desempenho.", "erro")
        return redirect(url_for("painel_professor") + "#esporte")

    try:
        aluno_id = int(aluno_id)

        from datetime import date
        data_validada = date.fromisoformat(data_registro)

        if data_validada > date.today():
            flash("A data do registro não pode ser futura.", "erro")
            return redirect(url_for("painel_professor") + "#esporte")

        conexao = conectar()
        cursor = conexao.cursor(dictionary=True)

        try:
            # Confere se o aluno pertence a uma turma do professor.
            cursor.execute(
                """
                SELECT u.id
                FROM usuarios u
                INNER JOIN alunos_turmas at
                    ON at.aluno_id = u.id
                INNER JOIN turmas t
                    ON t.id = at.turma_id
                LEFT JOIN turma_materias tm
                    ON tm.turma_id = t.id
                WHERE u.id = %s
                  AND u.tipo = 'aluno'
                  AND u.ativo = TRUE
                  AND (
                        t.professor_id = %s
                        OR tm.professor_id = %s
                  )
                LIMIT 1
                """,
                (aluno_id, session["usuario_id"], session["usuario_id"])
            )

            if not cursor.fetchone():
                flash("Aluno não encontrado em suas turmas.", "erro")
                return redirect(url_for("painel_professor") + "#esporte")

            cursor.execute(
                """
                INSERT INTO desempenho_esportivo (
                    aluno_id,
                    professor_id,
                    modalidade,
                    atividade,
                    resultado,
                    observacoes,
                    data_registro
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    aluno_id,
                    session["usuario_id"],
                    modalidade,
                    atividade,
                    resultado,
                    observacoes,
                    data_registro
                )
            )

            conexao.commit()
            flash("Desempenho registrado com sucesso!", "sucesso")

        finally:
            cursor.close()
            conexao.close()

    except ValueError:
        flash("Confira o aluno e a data informados.", "erro")

    except Exception as erro:
        current_app.logger.exception("Falha ao executar a operacao em %s", request.path)
        print("Erro ao cadastrar desempenho esportivo:", erro)
        flash("Não foi possível registrar o desempenho.", "erro")

    return redirect(url_for("painel_professor") + "#esporte")


# =====================================================
# ESPORTE - CADASTRAR EVENTO
# =====================================================

@app.route("/professor/esporte/eventos/cadastrar", methods=["POST"])
def cadastrar_evento_esportivo():

    if not professor_logado():
        return redirect(url_for("login"))
    if not professor_educacao_fisica_logado():
        flash("Acesso permitido somente a professores de Educação Física com permissão de Esporte.", "erro")
        return redirect(url_for("painel_professor"))

    titulo = request.form.get("titulo", "").strip()
    descricao = request.form.get("descricao", "").strip() or None
    data_evento = request.form.get("data_evento", "").strip()
    horario = request.form.get("horario", "").strip() or None
    local = request.form.get("local", "").strip()

    if not titulo or not data_evento or not local:
        flash("Preencha o título, a data e o local do evento.", "erro")
        return redirect(url_for("painel_professor") + "#esporte")

    try:
        from datetime import date, time

        data_validada = date.fromisoformat(data_evento)

        if data_validada < date.today():
            flash("A data do evento não pode estar no passado.", "erro")
            return redirect(url_for("painel_professor") + "#esporte")

        if horario:
            time.fromisoformat(horario)

        conexao = conectar()
        cursor = conexao.cursor()

        try:
            cursor.execute(
                """
                INSERT INTO eventos_esportivos (
                    professor_id,
                    titulo,
                    descricao,
                    data_evento,
                    horario,
                    local,
                    ativo
                )
                VALUES (%s, %s, %s, %s, %s, %s, TRUE)
                """,
                (
                    session["usuario_id"],
                    titulo,
                    descricao,
                    data_evento,
                    horario,
                    local
                )
            )

            conexao.commit()
            flash("Evento esportivo cadastrado!", "sucesso")

        finally:
            cursor.close()
            conexao.close()

    except ValueError:
        flash("Informe uma data ou horário válido.", "erro")

    except Exception as erro:
        current_app.logger.exception("Falha ao executar a operacao em %s", request.path)
        print("Erro ao cadastrar evento esportivo:", erro)
        flash("Não foi possível cadastrar o evento.", "erro")

    return redirect(url_for("painel_professor") + "#esporte")


# =====================================================
# ESPORTE - DESATIVAR EVENTO
# =====================================================

@app.route(
    "/professor/esporte/eventos/<int:evento_id>/desativar",
    methods=["POST"]
)
def desativar_evento_esportivo(evento_id):

    if not professor_logado():
        return redirect(url_for("login"))
    if not professor_educacao_fisica_logado():
        flash("Acesso permitido somente a professores de Educação Física com permissão de Esporte.", "erro")
        return redirect(url_for("painel_professor"))

    conexao = conectar()
    cursor = conexao.cursor()

    try:
        cursor.execute(
            """
            UPDATE eventos_esportivos
            SET ativo = FALSE
            WHERE id = %s
              AND professor_id = %s
            """,
            (evento_id, session["usuario_id"])
        )

        conexao.commit()

        if cursor.rowcount:
            flash("Evento desativado.", "sucesso")
        else:
            flash("Evento não encontrado.", "erro")

    except Exception as erro:
        current_app.logger.exception("Falha ao executar a operacao em %s", request.path)
        print("Erro ao desativar evento:", erro)
        flash("Não foi possível desativar o evento.", "erro")

    finally:
        cursor.close()
        conexao.close()

    return redirect(url_for("painel_professor") + "#esporte")

if __name__ == "__main__":
    app.run(debug=True)
