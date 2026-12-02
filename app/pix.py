"""Validação da configuração do botão "Apoie o projeto" e geração do Pix.

O código "copia e cola" (BR Code) segue o padrão EMV do Banco Central:
cada campo é ID (2 dígitos) + tamanho (2 dígitos) + valor, e no fim vem
um CRC16 de todo o texto. O QR code é só esse texto desenhado; quem
desenha é o front.
"""
import re
import unicodedata
import uuid
from decimal import Decimal, InvalidOperation

TIPOS_CHAVE = ("cpf", "cnpj", "email", "telefone", "aleatoria")
LOCAIS = ("topo", "inicio", "rodape", "menu")
MAX_VALORES = 8
VALOR_MAXIMO = Decimal("9999.99")

LIMITES = {
    "titulo": 60,
    "mensagem": 400,
    "texto_botao": 30,
    "nome_recebedor": 25,  # limite do campo 59 do BR Code
    "cidade": 15,          # limite do campo 60 do BR Code
    "descricao_pix": 40,
}

PADRAO = {
    "ativo": False,
    "tipo_chave": "email",
    "chave": "",
    "nome_recebedor": "",
    "cidade": "",
    "descricao_pix": "",
    "valores": [],
    "titulo": "Apoie o projeto",
    "mensagem": (
        "O Simu OAB é gratuito e feito por uma pessoa só. Se ele te ajudou "
        "a estudar, um Pix de qualquer valor ajuda a manter o site no ar."
    ),
    "texto_botao": "Apoie o projeto",
    "locais": ["rodape"],
}

_CONTROLE = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")
_EMAIL = re.compile(r"^[a-z0-9._%+-]+@[a-z0-9-]+(\.[a-z0-9-]+)*\.[a-z]{2,}$")


class ErroConfig(ValueError):
    pass


def _texto(dados, campo, obrigatorio=False, multilinha=False):
    valor = dados.get(campo, PADRAO[campo])
    if valor is None:
        valor = ""
    if not isinstance(valor, str):
        raise ErroConfig(f"O campo {campo} deve ser um texto.")
    if multilinha:
        valor = valor.replace("\r\n", "\n").replace("\r", "\n")
        valor = re.sub(r"\n{3,}", "\n\n", valor)
    else:
        valor = " ".join(valor.split())
    valor = _CONTROLE.sub("", valor).strip()
    if len(valor) > LIMITES[campo]:
        raise ErroConfig(
            f"O campo {campo} aceita no máximo {LIMITES[campo]} caracteres."
        )
    if obrigatorio and not valor:
        raise ErroConfig(f"Preencha o campo {campo}.")
    return valor


def _ascii_pix(texto):
    """Tira acentos e deixa só caracteres que todo banco aceita no BR Code."""
    sem_acento = unicodedata.normalize("NFKD", texto).encode("ascii", "ignore").decode()
    return re.sub(r"[^A-Za-z0-9 .,\-/]", "", sem_acento).strip()


def _digitos(texto):
    return re.sub(r"\D", "", texto)


def _cpf_valido(cpf):
    if len(cpf) != 11 or cpf == cpf[0] * 11:
        return False
    for tamanho in (9, 10):
        soma = sum(int(cpf[i]) * (tamanho + 1 - i) for i in range(tamanho))
        digito = (soma * 10) % 11 % 10
        if digito != int(cpf[tamanho]):
            return False
    return True


def _cnpj_valido(cnpj):
    if len(cnpj) != 14 or cnpj == cnpj[0] * 14:
        return False
    pesos = [5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2]
    for tamanho in (12, 13):
        p = pesos if tamanho == 12 else [6] + pesos
        soma = sum(int(cnpj[i]) * p[i] for i in range(tamanho))
        digito = 0 if soma % 11 < 2 else 11 - soma % 11
        if digito != int(cnpj[tamanho]):
            return False
    return True


def normalizar_chave(tipo, chave):
    """Devolve a chave no formato que o Pix espera ou lança ErroConfig."""
    chave = chave.strip()
    if tipo == "cpf":
        numero = _digitos(chave)
        if not _cpf_valido(numero):
            raise ErroConfig("CPF inválido.")
        return numero
    if tipo == "cnpj":
        numero = _digitos(chave)
        if not _cnpj_valido(numero):
            raise ErroConfig("CNPJ inválido.")
        return numero
    if tipo == "email":
        email = chave.lower()
        if len(email) > 77 or not _EMAIL.match(email):
            raise ErroConfig("Email da chave Pix inválido.")
        return email
    if tipo == "telefone":
        numero = _digitos(chave)
        if numero.startswith("55") and len(numero) in (12, 13):
            numero = numero[2:]
        if len(numero) not in (10, 11) or numero[0] == "0":
            raise ErroConfig("Telefone inválido. Use DDD + número, ex.: (11) 91234-5678.")
        return f"+55{numero}"
    if tipo == "aleatoria":
        try:
            return str(uuid.UUID(chave)).lower()
        except ValueError as erro:
            raise ErroConfig("Chave aleatória inválida.") from erro
    raise ErroConfig("Tipo de chave inválido.")


def _valores(dados):
    brutos = dados.get("valores", [])
    if brutos is None:
        brutos = []
    if not isinstance(brutos, list) or len(brutos) > MAX_VALORES:
        raise ErroConfig(f"Informe até {MAX_VALORES} valores sugeridos.")
    valores = []
    for bruto in brutos:
        if isinstance(bruto, bool) or not isinstance(bruto, (int, float, str)):
            raise ErroConfig("Valor sugerido inválido.")
        try:
            valor = Decimal(str(bruto).replace(",", ".")).quantize(Decimal("0.01"))
        except InvalidOperation as erro:
            raise ErroConfig("Valor sugerido inválido.") from erro
        if not valor.is_finite() or valor < 1 or valor > VALOR_MAXIMO:
            raise ErroConfig("Os valores sugeridos vão de R$ 1,00 a R$ 9.999,99.")
        if valor not in valores:
            valores.append(valor)
    return [float(valor) for valor in sorted(valores)]


def validar_config(dados):
    """Valida o que o admin enviou e devolve a configuração limpa."""
    if not isinstance(dados, dict):
        raise ErroConfig("Envie a configuração como um objeto JSON.")

    ativo = dados.get("ativo", False)
    if not isinstance(ativo, bool):
        raise ErroConfig("O campo ativo deve ser verdadeiro ou falso.")

    tipo = dados.get("tipo_chave", PADRAO["tipo_chave"])
    if tipo not in TIPOS_CHAVE:
        raise ErroConfig("Tipo de chave inválido.")

    chave = dados.get("chave", "") or ""
    if not isinstance(chave, str) or len(chave) > 100:
        raise ErroConfig("Chave Pix inválida.")
    chave = normalizar_chave(tipo, chave) if chave.strip() else ""

    locais = dados.get("locais", PADRAO["locais"])
    if not isinstance(locais, list) or not all(isinstance(l, str) for l in locais):
        raise ErroConfig("Informe os locais como uma lista.")
    if set(locais) - set(LOCAIS):
        raise ErroConfig("Local do botão inválido.")

    config = {
        "ativo": ativo,
        "tipo_chave": tipo,
        "chave": chave,
        "nome_recebedor": _ascii_pix(_texto(dados, "nome_recebedor")),
        "cidade": _ascii_pix(_texto(dados, "cidade")),
        "descricao_pix": _ascii_pix(_texto(dados, "descricao_pix")),
        "valores": _valores(dados),
        "titulo": _texto(dados, "titulo"),
        "mensagem": _texto(dados, "mensagem", multilinha=True),
        "texto_botao": _texto(dados, "texto_botao"),
        "locais": [local for local in LOCAIS if local in locais],
    }

    if ativo:
        faltando = [
            nome for campo, nome in (
                ("chave", "a chave Pix"),
                ("nome_recebedor", "o nome de quem recebe"),
                ("cidade", "a cidade"),
                ("titulo", "o título"),
                ("texto_botao", "o texto do botão"),
            ) if not config[campo]
        ]
        if faltando:
            raise ErroConfig("Para ativar, preencha " + ", ".join(faltando) + ".")
        if not config["locais"]:
            raise ErroConfig("Para ativar, escolha pelo menos um lugar para o botão.")
    if config["chave"] and len(_conta(config)) > 99:
        raise ErroConfig("Chave e descrição do Pix juntas ficaram longas demais. Encurte a descrição.")
    return config


def _campo(id_, valor):
    return f"{id_}{len(valor):02d}{valor}"


def _crc16(texto):
    """CRC16-CCITT (polinômio 0x1021, início 0xFFFF), exigido pelo Pix."""
    crc = 0xFFFF
    for byte in texto.encode("utf-8"):
        crc ^= byte << 8
        for _ in range(8):
            crc = ((crc << 1) ^ 0x1021) if crc & 0x8000 else crc << 1
            crc &= 0xFFFF
    return f"{crc:04X}"


def _conta(config):
    """Campo 26: identifica o Pix e a chave de quem recebe."""
    conta = _campo("00", "br.gov.bcb.pix") + _campo("01", config["chave"])
    if config.get("descricao_pix"):
        conta += _campo("02", config["descricao_pix"])
    return conta


def gerar_payload(config, valor=None):
    """Monta o Pix "copia e cola" de uma configuração já validada."""
    conta = _conta(config)

    texto = (
        _campo("00", "01")
        + _campo("26", conta)
        + _campo("52", "0000")
        + _campo("53", "986")
    )
    if valor:
        texto += _campo("54", f"{Decimal(str(valor)):.2f}")
    texto += (
        _campo("58", "BR")
        + _campo("59", config["nome_recebedor"])
        + _campo("60", config["cidade"])
        + _campo("62", _campo("05", "***"))
        + "6304"
    )
    return texto + _crc16(texto)
