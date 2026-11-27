
import os
import sys
from getpass import getpass

sys.path.insert(
    0,
    os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
)

from database.conexao import conectar
from werkzeug.security import generate_password_hash

print("=== REDEFINIR SENHA - CIEPS INT ===")

email = input("E-mail do aluno: ").strip()
nova_senha = getpass("Digite a nova senha: ")

if not email or not nova_senha:
    print("Preencha todos os campos!")

else:
    conexao = None
    cursor = None

    try:
        conexao = conectar()
        cursor = conexao.cursor()

        cursor.execute(
            """
            SELECT id, nome, tipo
            FROM usuarios
            WHERE email = %s
            """,
            (email,)
        )

        usuario = cursor.fetchone()

        if usuario is None:
            print("Usuário não encontrado.")

        elif usuario[2] != "aluno":
            print("Esse e-mail não pertence a um aluno.")

        else:
            senha_hash = generate_password_hash(nova_senha)

            cursor.execute(
                """
                UPDATE usuarios
                SET senha_hash = %s
                WHERE id = %s
                """,
                (senha_hash, usuario[0])
            )

            conexao.commit()

            print("\nSenha redefinida com sucesso!")
            print("Aluno:", usuario[1])
            print("Agora ele pode entrar com a nova senha.")

    except Exception as erro:
        if conexao:
            conexao.rollback()

        print("Erro ao redefinir senha:", erro)

    finally:
        if cursor:
            cursor.close()

        if conexao:
            conexao.close()
