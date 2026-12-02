"""O botão de apoio pode ir para o topo da página inicial."""
from app.pix import validar_config
from test_apoio import CONFIG


def test_aceita_o_topo_da_pagina_inicial():
    config = validar_config({**CONFIG, "locais": ["rodape", "topo"]})
    assert config["locais"] == ["topo", "rodape"]
