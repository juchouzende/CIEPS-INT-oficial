
import os
import sys

sys.path.insert(
    0,
    os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
)

from database.conexao import conectar
from werkzeug.security import generate_password_hash

print("=== CADASTRO DE USUÁRIO CIEPS INT ===")

nome = input("Nome do usuário: ").strip()
email = input("E-mail: ").strip()
senha = input("Senha: ")
tipo = input("Tipo (aluno, professor ou administrador): ").strip().lower()

tipos_permitidos = ["aluno", "professor", "administrador"]

if not nome or not email or not senha:
    print("Preencha todos os campos!")

elif tipo not in tipos_permitidos:
    print("Tipo inválido! Escolha aluno, professor ou administrador.")

else:
    conexao = None
    cursor = None

    try:
        conexao = conectar()
        cursor = conexao.cursor()

        comando = """
            INSERT INTO usuarios (nome, email, senha_hash, tipo)
            VALUES (%s, %s, %s, %s)
        """

        dados = (
            nome,
            email,
            generate_password_hash(senha),
            tipo
        )

        cursor.execute(comando, dados)
        conexao.commit()

        print("\nUsuário cadastrado com sucesso!")
        print("Nome:", nome)
        print("Tipo:", tipo)

    except Exception as erro:
        if conexao:
            conexao.rollback()

        print("Erro ao cadastrar usuário:", erro)

    finally:
        if cursor:
            cursor.close()

        if conexao:
            conexao.close()
