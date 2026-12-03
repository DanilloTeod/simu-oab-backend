"""Primeiras novidades do site, gravadas uma única vez quando a tabela nasce.

Depois disso tudo é editado pelo painel admin (aba Novidades).
"""

NOVIDADES_INICIAIS = [
    {
        "data": "2026-12-03",
        "tipo": "novo",
        "titulo": "Mapa da prova ao revisar um simulado",
        "texto": "No histórico, cada simulado abre numa janela com a revisão de uma questão por vez e um mapa colorido da prova.",
        "itens": [
            "Verde para acerto, vermelho para erro, cinza para questão em branco e marcação própria para anuladas.",
            "Opção \"Só erros\" para revisar apenas o que você errou.",
            "O mesmo mapa aparece na tela de resultado, logo depois de terminar o simulado.",
        ],
        "link_to": "/conta/historico",
        "link_label": "Abrir meu histórico",
    },
    {
        "data": "2026-12-03",
        "tipo": "melhoria",
        "titulo": "Nova página inicial",
        "texto": "Cada tipo de simulado ganhou um cartão com botão próprio, e quem ainda não tem conta pode testar uma questão de exemplo antes de começar.",
        "link_to": "/",
        "link_label": "Ver a página inicial",
    },
    {
        "data": "2026-12-02",
        "tipo": "correcao",
        "titulo": "Gabaritos conferidos com a FGV",
        "texto": "Depois do aviso de um aluno, conferimos o gabarito de todas as edições com o gabarito oficial da FGV.",
        "itens": [
            "36 questões estavam com a alternativa correta errada e foram corrigidas.",
            "As questões 1 e 74 do 43º Exame agora aparecem como anuladas.",
            "Os simulados já salvos são recorrigidos com o gabarito certo, e a nota do histórico é atualizada.",
        ],
    },
    {
        "data": "2026-12-02",
        "tipo": "correcao",
        "titulo": "Revisão do texto das questões",
        "texto": "Corrigimos cerca de 520 palavras quebradas nos comentários, juntamos matérias que apareciam com nomes diferentes e escrevemos o comentário das 3 questões que ainda não tinham.",
    },
    {
        "data": "2026-12-02",
        "tipo": "novo",
        "titulo": "Simulado rápido e cartão para compartilhar",
        "texto": "Dez questões sorteadas de todas as matérias, sem cronômetro e sem precisar de conta. No fim, você pode gerar um cartão com sua nota para o Stories ou o WhatsApp.",
        "link_to": "/",
        "link_label": "Fazer um simulado rápido",
    },
    {
        "data": "2026-12-02",
        "tipo": "melhoria",
        "titulo": "Celular com cara de aplicativo",
        "texto": "O site pode ser instalado na tela de início do celular e ficou mais confortável de usar, sem rolagem lateral e com a barra de navegação sempre visível.",
    },
    {
        "data": "2026-12-02",
        "tipo": "melhoria",
        "titulo": "Seu simulado não se perde",
        "texto": "Se o servidor estiver atualizando na hora de salvar, o site tenta de novo sozinho e guarda o simulado no navegador até conseguir enviar.",
    },
    {
        "data": "2026-12-02",
        "tipo": "novo",
        "titulo": "Privacidade e controle dos seus dados",
        "texto": "Publicamos a Política de privacidade e os Termos de uso. Em Minha conta você pode baixar seus dados, excluir a conta e escolher se quer receber avisos por email.",
        "link_to": "/privacidade",
        "link_label": "Ler a política de privacidade",
    },
    {
        "data": "2026-12-01",
        "tipo": "novo",
        "titulo": "Estatísticas mais completas",
        "texto": "Veja seu desempenho por simulado, por dia, por edição ou por matéria, escolha o período, defina uma meta pessoal e acompanhe sua constância nas últimas 26 semanas.",
        "link_to": "/conta/estatisticas",
        "link_label": "Ver minhas estatísticas",
    },
    {
        "data": "2026-12-01",
        "tipo": "novo",
        "titulo": "Reportar erro numa questão",
        "texto": "Durante a prova, o botão \"Reportar erro\" avisa o suporte sobre um problema na questão. Também dá para falar com o suporte pelo rodapé da página inicial.",
    },
    {
        "data": "2026-11-30",
        "tipo": "novo",
        "titulo": "Site novo",
        "texto": "O Simu OAB foi refeito do zero: visual novo, temas de cores, menu lateral e uma área Minha conta com histórico, estatísticas e preferências.",
    },
]
