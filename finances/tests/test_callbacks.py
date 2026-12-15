"""Smoke tests dos callbacks: exercita cada callback com os CSVs do repo.

Os callbacks gravam CSV no diretorio de trabalho, entao a fixture copia os dados
para um tmpdir e faz chdir — nenhum teste toca os arquivos do repo.
"""

import os
import shutil
import sys
from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parent.parent
THEME = "https://cdn.jsdelivr.net/npm/bootswatch@5/dist/quartz/bootstrap.min.css"


@pytest.fixture(scope="session", autouse=True)
def workdir(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("mybudget")
    for csv in ROOT.glob("*.csv"):
        shutil.copy(csv, tmp)
    cwd = os.getcwd()
    os.chdir(tmp)
    sys.path.insert(0, str(ROOT))
    yield tmp
    os.chdir(cwd)


@pytest.fixture(scope="session")
def mod(workdir):
    import myindex
    from components import dashboards, extratos, sidebar

    return myindex, dashboards, extratos, sidebar


@pytest.fixture(scope="session")
def dados(mod):
    myindex = mod[0]
    return myindex.df_receitas_aux, myindex.df_despesas_aux


@pytest.mark.parametrize("rota", ["/", "/dashboards", "/extratos"])
def test_rotas_renderizam(mod, rota):
    assert mod[0].render_page_content(rota) is not None


def test_extratos(mod, dados):
    _, _, extratos, _ = mod
    _, despesas = dados
    assert extratos.imprimir_tabela(despesas) is not None
    assert extratos.bar_chart(despesas, THEME) is not None
    assert extratos.display_desp(despesas).startswith("R$")


def test_dashboards(mod, dados):
    _, dashboards, _, _ = mod
    receitas, despesas = dados
    cats_r = list(pd.DataFrame(receitas).Categoria.unique())
    cats_d = list(pd.DataFrame(despesas).Categoria.unique())

    assert dashboards.saldo_total(despesas, receitas).startswith("R$")
    assert len(dashboards.populate_dropdown_receita(receitas)) == 3
    assert len(dashboards.populate_dropdown_despesa(despesas)) == 3
    assert dashboards.graph1_show(despesas, receitas, cats_d, cats_r, THEME) is not None
    assert dashboards.graph2_show(receitas, despesas, cats_r, cats_d, "2022-01-01", "2030-01-01", THEME) is not None
    assert dashboards.pie_receita(receitas, cats_r, THEME) is not None
    assert dashboards.pie_despesa(despesas, cats_d, THEME) is not None


def test_modais(mod):
    _, _, _, sidebar = mod
    assert sidebar.toggle_modal_receita(1, False) is True
    assert sidebar.toggle_modal_despesa(1, False) is True
    assert sidebar.toggle_modal_perfil(1, False) is True


def test_add_categoria(mod):
    _, _, _, sidebar = mod
    ret = sidebar.add_category_despesa(1, 0, "Teste", [], {"Categoria": {0: "Alimentação"}})
    assert {"label": "Teste", "value": "Teste"} in ret[2]
    ret = sidebar.add_category_receita(1, 0, "Teste", [], {"Categoria": {0: "Salário"}})
    assert {"label": "Teste", "value": "Teste"} in ret[2]


def test_salvar_receita(mod, dados):
    _, _, _, sidebar = mod
    receitas, _ = dados
    antes = len(pd.DataFrame(receitas))
    ret = sidebar.salve_form_receita(1, "salario set", "1000.50", "2026-09-07", [1], ["Salário"], receitas)
    df = pd.DataFrame(ret)
    assert len(df) == antes + 1
    linha = df.iloc[-1]
    assert linha["Categoria"] == "Salário"
    assert linha["Descrição"] == "salario set"
    assert linha["Valor"] == 1000.50


def test_salvar_despesa(mod, dados):
    """Regressao: os parametros estavam desalinhados com os States e `categoria`
    ficava indefinido — gravar uma despesa levantava NameError."""
    _, _, _, sidebar = mod
    _, despesas = dados
    antes = len(pd.DataFrame(despesas))
    ret = sidebar.salve_form_despesa(1, "12.345", [1], ["Alimentação"], "2026-09-07", "almoco", despesas)
    df = pd.DataFrame(ret)
    assert len(df) == antes + 1
    linha = df.iloc[-1]
    assert linha["Categoria"] == "Alimentação"
    assert linha["Descrição"] == "almoco"
    assert linha["Valor"] == 12.35
