# Simulado OAB — Backend

API REST para cadastro e autenticação de estudantes e persistência dos resultados dos simulados do projeto [Simulado OAB](https://github.com/DanilloTeod/simu-oab). A aplicação foi construída com Flask, Flask-SQLAlchemy, SQLite e JWT.

## Funcionalidades

- Cadastro de estudantes com confirmação por código enviado por email e senha armazenada como hash.
- Login com Google (ID token conferido no servidor).
- Login e emissão de token JWT com validade técnica de 8 horas (renovado durante o uso) e expiração por uma hora sem atividade.
- Consulta do perfil do estudante autenticado.
- Salvamento do resultado e das respostas de um simulado.
- Histórico de simulados protegido por JWT.
- Painel administrativo com gestão de contas, permissões e simulados.
- Último acesso registrado para cada conta no painel administrativo.
- Lista de contas autenticadas com atividade nos últimos dois minutos.
- Exclusão que remove os dados pessoais e preserva os simulados anonimizados.
- Permissões de administrador persistidas no banco de dados.
- Suporte: "reportar erro" na questão durante a prova e "falar com o suporte" na página inicial, enviados por email com os dados da conta, da questão e a data/hora.
- Apoiadores: quem fez um Pix de apoio informa nome e email ("Já fiz meu Pix"); o admin confere no banco e envia o email de agradecimento pelo painel.
- Criação das tabelas SQLite durante a inicialização da aplicação.

As questões do exame **não** são servidas por esta API: o frontend carrega os arquivos JSON de questões localmente. O backend guarda apenas o gabarito (`app/data/gabaritos.json`) para corrigir os simulados no servidor.

## Requisitos

- Python 3.10 ou superior.
- `pip`.

## Executar localmente

No diretório do backend:

```bash
cd simu-oab-backend
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

Configure a chave usada para assinar os tokens. É possível defini-la no ambiente:

```bash
python -c "import secrets; print(secrets.token_hex(32))"
```

Copie o valor gerado para `JWT_SECRET_KEY` no ambiente local e no painel do
serviço de produção. Use uma chave diferente para cada ambiente; trocá-la
revoga todos os JWTs e links de redefinição de senha existentes. Nunca publique
o valor ou o arquivo `.env`. `.env.example` contém apenas nomes e valores não
secretos.

Copie `.env.example` para `.env` e preencha as variáveis necessárias:

```dotenv
JWT_SECRET_KEY=<cole-aqui-o-valor-aleatorio-gerado>
DATABASE_URL=sqlite:///banco_dados.db
FRONTEND_ORIGINS=http://localhost:5173,https://simu-oab.vercel.app
RATELIMIT_STORAGE_URI=memory://
# Email: use as variáveis SMTP_* (ex.: Gmail com senha de app) OU BREVO_API_KEY
BREVO_API_KEY=
SMTP_HOST=smtp.example.com
SMTP_PORT=587
SMTP_USERNAME=usuario-smtp
SMTP_PASSWORD=senha-smtp
SMTP_USE_TLS=true
MAIL_FROM=Simulado OAB <noreply@example.com>
# Opcional: para onde vão as mensagens de suporte (padrão: o endereço de MAIL_FROM)
SUPPORT_EMAIL=suporte@example.com
# Opcional: máximo de emails do "Escrever email" em 24 horas (padrão 400; o Gmail aceita ~500/dia)
AVISOS_LIMITE_24H=400
FRONTEND_URL=https://simu-oab.vercel.app
```

`DATABASE_URL` pode apontar para um arquivo SQLite absoluto. Sem essa variável, o app usa `instance/banco_dados.db` relativo à aplicação. `FRONTEND_ORIGINS` recebe uma lista de origens permitidas separadas por vírgula; o padrão permite Vite local e `https://simu-oab.vercel.app`. `ADMIN_EMAILS` recebe emails separados por vírgula e concede a permissão administrativa inicial a essas contas. Cadastre a conta com esse email e faça login; depois, administradores podem conceder a permissão a outras contas pelo painel. Contas configuradas em `ADMIN_EMAILS` ficam protegidas contra remoção da permissão e exclusão até que o email seja retirado da variável.

O Flask-Limiter limita login (10/minuto por IP e 8 a cada 15 minutos por e-mail), presença (20/minuto), cadastro (5/hora), recuperação
de senha (3/hora) e redefinição (10/hora). `RATELIMIT_STORAGE_URI` aceita uma
URI de armazenamento compatível; `memory://` é conveniente para desenvolvimento,
mas não compartilha contadores entre processos e perde os contadores ao reiniciar.
Configure Redis ou outro armazenamento compartilhado no deploy com múltiplos
workers. Atrás de proxy reverso (ex.: PythonAnywhere), defina `TRUSTED_PROXIES=1` para que o limite use o IP real do cliente; deixe `0` se o app for exposto diretamente.

Os emails (código de cadastro, recuperação de senha, suporte, avisos do Pix e agradecimento aos apoiadores) saem pelo módulo `app/email.py`, de um destes jeitos:

- **SMTP**, por exemplo o Gmail com senha de app (`SMTP_HOST=smtp.gmail.com`; o PythonAnywhere gratuito bloqueia SMTP, mas abre exceção para o Gmail): `SMTP_HOST`, `SMTP_USERNAME`, `SMTP_PASSWORD` e `MAIL_FROM`; `SMTP_PORT` assume `587` e `SMTP_USE_TLS` assume `true` quando omitidos. `SMTP_USE_TLS=false` desativa STARTTLS e deve ser usado somente quando o servidor SMTP estiver em uma rede confiável.
- **API HTTP da Brevo** (`api.brevo.com` está na allowlist do PythonAnywhere gratuito; exige remetente verificado e, para boa entrega, domínio próprio autenticado): defina `BREVO_API_KEY` e `MAIL_FROM`. Se `BREVO_API_KEY` estiver definida, ela tem prioridade sobre o SMTP.

`MAIL_FROM` aceita `email@dominio` ou `Nome <email@dominio>`; no Gmail, use o mesmo endereço da conta de `SMTP_USERNAME`, e na Brevo, um remetente verificado. `FRONTEND_URL` é a origem pública do frontend e recebe o link `/?reset_token=...`. Na recuperação de senha, sem configuração ou em caso de falha no envio, a API mantém a resposta genérica e registra o erro no log do servidor. No cadastro, a falha no envio do código responde `503` (o aluno pode tentar de novo) e também é registrada no log. Nunca configure credenciais de email no frontend.

Todos os emails têm versão em texto e em HTML com a mesma moldura (logo, cartão e rodapé), montada em `app/email_layout.py`; os textos de cada email ficam em `app/emails.py`. A logo e a arte de agradecimento (`app/static/email/`) vão anexadas ao próprio email (Content-ID), então aparecem no Gmail sem depender de outro servidor. Para refazer as imagens, edite os HTML de `scripts/imagens_email/` e rode `node scripts/imagens_email/gerar.mjs` (precisa do Playwright para Node).

### Login com Google

`POST /api/login/google` recebe `{"credential": "<ID token>"}` gerado pelo botão do Google no frontend. O backend confere assinatura, validade, emissor, destinatário e a confirmação do email. No primeiro acesso, o login vincula ou cria uma conta quando o Google é o provedor do endereço (Gmail ou Workspace). Para endereços externos, use email e senha ou o cadastro com código do Simu OAB. Contas já vinculadas entram pelo identificador Google (`google_sub`).

Configure `GOOGLE_CLIENT_ID` com o ID de cliente OAuth criado no Google Cloud (tipo "Aplicativo da Web"). Ele não é segredo e é o mesmo valor usado no frontend. Sem ele, a rota responde 503. A validação baixa as chaves públicas de `www.googleapis.com`, domínio liberado na conta gratuita do PythonAnywhere.

Inicie o servidor:

```bash
python run.py
```

Por padrão, o Flask inicia em `http://127.0.0.1:5000`. A aplicação encerra com erro se `JWT_SECRET_KEY` não estiver configurada, tiver menos de 32 caracteres ou for um valor de exemplo conhecido. As respostas da API incluem CSP restritiva e headers contra MIME sniffing e framing; HSTS é habilitado fora de debug/teste. Na inicialização, as tabelas são criadas no SQLite em `instance/banco_dados.db` se ainda não existirem; as colunas de permissão, exclusão lógica, versão de autenticação e última atividade também são adicionadas às instalações existentes. Após atualizar para esta versão, estudantes precisarão fazer login novamente para iniciar o controle de inatividade.

## API

As rotas recebem e retornam JSON. Os exemplos usam a base local `http://127.0.0.1:5000`.

### `POST /api/cadastro`

Primeira etapa do cadastro. Nome, email e senha são obrigatórios; a senha deve ter pelo menos oito caracteres. O email é normalizado para minúsculas. A conta **ainda não é criada**: os dados ficam na tabela `cadastro_pendente` e um código de 6 dígitos (válido por 15 minutos) é enviado para o email. Repetir o cadastro com o mesmo email substitui o pendente anterior e manda um código novo.

```json
{
  "nome": "Ana Silva",
  "email": "ana@example.com",
  "senha": "senha-com-oito-caracteres"
}
```

Resposta `202`:

```json
{
  "mensagem": "Enviamos um código de confirmação para o seu email.",
  "verificacao_pendente": true,
  "email": "ana@example.com"
}
```

Retorna `400` para dados inválidos, `409` quando o email já está cadastrado e `503` se o email não pôde ser enviado.

### `POST /api/cadastro/confirmar`

Segunda etapa: recebe `{"email": "...", "codigo": "123456"}`, cria a conta e já devolve o mesmo corpo do login (`token`, `estudante`, `is_admin`...), com status `201`. Código errado responde `400` dizendo quantas tentativas restam; depois de 5 erros, ou passados 15 minutos, o código deixa de valer e é preciso pedir outro. Contas criadas antes desta etapa existir continuam funcionando normalmente.

### `POST /api/cadastro/reenviar`

Recebe `{"email": "..."}` e manda um código novo (o anterior deixa de valer). Responde `200` com mensagem genérica mesmo sem cadastro pendente, e `429` com `aguardar_segundos` se o último código foi enviado há menos de 60 segundos.

### `POST /api/login`

Autentica com email e senha:

```json
{
  "email": "ana@example.com",
  "senha": "senha-com-oito-caracteres"
}
```

Resposta `200`:

```json
{
  "mensagem": "Login aprovado",
  "token": "<jwt>",
  "estudante": {
    "id": 1,
    "nome": "Ana Silva"
  },
  "is_admin": false,
  "can_use_personal_theme": false
}
```

Retorna `400` se os dados estiverem ausentes ou inválidos e `401` se as credenciais não forem válidas.

### `GET /api/perfil`

Retorna `id`, `nome`, `email`, `is_admin` e `can_use_personal_theme` do estudante autenticado. Envie o token no cabeçalho:

```http
Authorization: Bearer <jwt>
```

Retorna `404` se o estudante associado ao token não existir. As rotas protegidas exigem um token válido e não expirado.

### `PATCH /api/perfil`

Atualiza nome, senha ou preferência de avisos da própria conta. A troca da senha exige `senha_atual` e a nova senha deve ter ao menos oito caracteres.

```json
{
  "nome": "Ana Silva",
  "senha_atual": "senha-atual",
  "nova_senha": "nova-senha-segura"
}
```

Também aceita `{"aceita_avisos": true|false}` sozinho (sem senha): é a opção "Receber avisos por email" de Minha conta.

Resposta `200` contém `estudante` atualizado (`id`, `nome`, `email`, `is_admin`, `aceita_avisos`) e um novo `token`. Alterar a senha invalida os tokens anteriores. Use o token retornado.

### `POST /api/perfil/email` e `POST /api/perfil/email/confirmar`

Envie `email` e `senha_atual` para solicitar um código de seis dígitos no endereço novo. A API retorna `202` e mantém o endereço antigo. Envie `codigo` à confirmação usando a mesma sessão em até 15 minutos e cinco tentativas. A confirmação atualiza o email, invalida os tokens anteriores e retorna `email` e `token`. Endereços administrativos reservados são bloqueados nesta operação.

### `POST /api/sessao/sair`

Recebe o JWT no cabeçalho e retorna `204`. O servidor revoga os tokens daquela sessão, inclusive os emitidos por renovação. Outras sessões da mesma conta continuam válidas. Após a atualização, tokens emitidos antes do cadastro de sessões no servidor exigem novo login.

### `GET /api/perfil/dados`

Baixa um JSON com tudo o que o servidor guarda sobre a conta logada (dados da conta, simulados e respostas do "revisar erros"). Atende ao direito de acesso e portabilidade da LGPD. Limite de 10 por hora.

### `DELETE /api/perfil`

O próprio aluno exclui a conta com `{"senha_atual": "..."}`. Quem começou com Google pode definir uma senha em "Esqueci minha senha". A exclusão apaga simulados, respostas e avisos de Pix vinculados, desassocia presenças, remove nome e email e revoga as sessões. O último administrador e os emails de `ADMIN_EMAILS` não podem se excluir (409). Limite de 10 por hora.

### `POST /api/senha/recuperar`

Solicita email de recuperação com `{"email":"ana@example.com"}`. Sempre retorna `200` e a mesma mensagem, exista ou não uma conta com esse email. O link enviado usa `FRONTEND_URL/?reset_token=...`; o token expira em uma hora.

### `POST /api/senha/redefinir`

Redefine a senha com o token recebido e uma senha de pelo menos oito caracteres:

```json
{
  "token": "<reset_token>",
  "senha": "nova-senha-segura"
}
```

Tokens expirados, inválidos ou já utilizados retornam `400`. Após a redefinição, a conta precisa fazer login novamente e todas as sessões anteriores são invalidadas.
As rotas anteriores `/api/password/forgot` e `/api/password/reset` continuam disponíveis como aliases.

### `POST /api/simulados/salvar`

Rota protegida. Envie o cabeçalho `Authorization: Bearer <jwt>` e os dados usados pelo frontend:

```json
{
  "edition": 45,
  "total_questions": 25,
  "score": 18,
  "answers": [
    {
      "question_id": 1,
      "subject": "Ética",
      "selected_option": "a",
      "is_correct": true
    }
  ]
}
```

`score`, `subject` e `is_correct` são opcionais e **ignorados**: o servidor corrige cada resposta com o próprio gabarito, para que a nota não possa ser forjada pelo navegador. Questões anuladas valem ponto para qualquer alternativa, como na OAB.

**Treino por matéria com várias edições.** Envie `"edition": 0` e coloque a edição em cada resposta (`{"edition": 45, "question_id": 30, "selected_option": "c"}`). O servidor corrige cada resposta pelo gabarito da sua edição, guarda `edicao_prova = 0` e mantém a `edition` dentro de cada resposta salva, que o histórico devolve e a revisão de erros usa. O limite continua 80 questões.

O resultado fica associado ao estudante identificado pelo token. Resposta `201`, com a nota e as respostas já corrigidas:

```json
{
  "mensagem": "Simulado salvo com sucesso!",
  "resultado_id": 1,
  "score": 1,
  "total_questions": 25,
  "answers": [
    {"question_id": 1, "subject": "etica", "selected_option": "a", "is_correct": true}
  ]
}
```

O servidor valida o payload: `edition` precisa ter gabarito em `app/data/gabaritos.json`, `total_questions` entre 1 e o número de questões da edição (máximo 80), cada `question_id` precisa existir na edição e aparecer uma vez só, no máximo uma resposta por questão do total, alternativas `a`–`d` e corpo de até 256 KB. Payloads inválidos retornam `400`. Limite de 30 salvamentos por hora.

#### Atualizar o gabarito

Ao adicionar uma edição ou corrigir um gabarito no frontend, gere o arquivo de novo e faça commit dele:

```bash
python scripts/gerar_gabaritos.py ../simu-oab/public/data
```

Uma edição que não estiver no arquivo é recusada com `400` ao salvar.

Sem token válido, a extensão JWT rejeita a requisição. O registro contém edição, quantidade total de questões, pontuação, respostas marcadas e data de envio.

### `GET /api/estatisticas`

Rota protegida. Agrega os simulados do estudante autenticado: `completed_simulations`, `questions_answered`, `correct_answers`, `overall_accuracy` (%), `subjects` (lista com `subject`, `answered`, `correct`, `accuracy`, do melhor para o pior) e `evolution` (últimos 20 simulados com `percentage`).

### `GET /api/revisao/erros`

Rota protegida do modo "revisar erros". Lista as questões cuja tentativa mais recente (somando simulados e revisões) está errada: `total_pending`, `subjects` (`subject`, `pending`, `accuracy`, da matéria mais fraca para a mais forte) e `questions` (`edition`, `question_id`, `subject`, `times_wrong`, `last_selected_option`, `last_wrong_at`), priorizando matérias com menor taxa de acerto, depois as questões erradas mais vezes.

### `POST /api/revisao/salvar`

Rota protegida. Recebe `{"answers": [...]}` com até 80 respostas, cada uma com `edition`, `question_id` e `selected_option` (a revisão mistura edições). A correção e a matéria vêm do gabarito do servidor, como no simulado. As respostas ficam na tabela `resposta_revisao`: não contam como simulado concluído nem entram no gráfico de evolução, mas acertar uma questão aqui a tira da lista de erros.

### `POST /api/suporte`

Rota pública (o JWT é opcional). Recebe `tipo` (`"questao"` para erro na questão ou `"suporte"`), `mensagem` (5 a 2000 caracteres), `pagina` e, para visitantes, `email_contato` opcional. Com `tipo: "questao"`, envia também `questao` com `edicao` e `numero` (conferidos no gabarito) e, opcionalmente, `posicao`, `total`, `modo`, `enunciado`, `alternativas` e `alternativa_marcada`. A API manda um email para `SUPPORT_EMAIL` (ou o endereço de `MAIL_FROM`) com a mensagem, os dados da conta lidos do banco (id, nome, email...), ou "visitante", a data/hora do servidor, navegador e IP. O `Reply-To` é o email do aluno, então dá para responder direto. Token vencido ou inválido não bloqueia: a mensagem segue como visitante. Limites: 5 envios a cada 10 minutos e 20 por dia por IP, e 200 por dia no site todo. Falha no envio responde `503`.

### `GET /api/apoio`

Rota pública do botão "Apoie o projeto" (Pix). Desligado (o padrão), responde só `{"ativo": false}`. Ligado, devolve título, mensagem, texto do botão, lugares onde ele aparece, a chave, nome e cidade de quem recebe e `opcoes`: o Pix "copia e cola" (BR Code, montado em `app/pix.py`) para "qualquer valor" e para cada valor sugerido. O front só desenha o QR code a partir desse texto. Cache de 60 segundos; não registra nada sobre quem abriu.

### `POST /api/apoio/confirmacao`

"Já fiz meu Pix": recebe `{"nome": "...", "email": "...", "valor": "10,50", "mensagem": "..."}` (valor e mensagem opcionais) e responde `201`. Só funciona com o apoio ligado (`404` se desligado). Um novo aviso de visitante fica sem vínculo. Com sessão, um reenvio com o mesmo email só atualiza um aviso pendente da própria conta. Manda um email ao suporte com o link do painel. Limites: 3 por 10 minutos e 10 por dia por IP, 100 por dia no site todo.

### `GET /api/simulados/historico`

Aceita `page` (padrão `1`) e `per_page` (padrão `20`, máximo `100`). O corpo da
resposta continua sendo uma lista JSON; os headers `X-Total-Count`, `X-Page`,
`X-Per-Page` e `X-Total-Pages` informam os metadados. Valores fora dos limites
retornam `400`.

Rota protegida. Envie o JWT no cabeçalho `Authorization: Bearer <jwt>`. A resposta contém somente os simulados do estudante autenticado, do mais recente para o mais antigo:

```json
[
  {
    "id": 1,
    "edition": 45,
    "total_questions": 25,
    "score": 18,
    "answers": [
      {
        "question_id": 1,
        "subject": "etica",
        "selected_option": "a",
        "is_correct": true
      }
    ],
    "submitted_at": "2026-10-31T14:08:44+00:00"
  }
]
```

O frontend usa a edição e os identificadores das respostas para carregar os enunciados, alternativas, gabaritos e comentários do arquivo de questões correspondente.

### Rotas administrativas

Todas as rotas abaixo exigem `Authorization: Bearer <jwt>` de alguém com acesso à área correspondente do painel (ver **Cargos e permissões** abaixo). O painel frontend oferece formulários para criar contas e ações para dar cargos e excluir contas.

#### Cargos e permissões

- **Owner**: acesso a tudo e à aba Cargos. São as contas cujos emails estão em `OWNER_EMAILS` (separados por vírgula). Sem essa variável, os emails de `ADMIN_EMAILS` são os owners; sem nenhuma das duas, todo administrador é owner (comportamento antigo). Owners viram administradores sozinhos, não mudam de cargo e não podem ser excluídos pelo painel.
- **Administrador** (`estudante.is_admin`): todas as áreas, menos Cargos.
- **Cargo** (`estudante.cargo_id`, tabela `cargo`): só as áreas marcadas. Áreas: `visao_geral`, `alunos` (ver/editar alunos, temas, apagar histórico), `excluir_contas`, `nova_conta`, `excluidas`, `apoio`, `apoiadores`, `emails`, `novidades`.

Só owners dão cargos, criam contas de administrador e mexem (editar, excluir, apagar histórico) em contas que têm acesso ao painel. O login e o perfil devolvem `is_admin: true` para quem tem acesso a pelo menos uma área; o painel (`GET /api/admin/dashboard`) devolve `access: {owner, areas}` e só as partes liberadas (`summary`/`online_users` com `visao_geral`, `deleted_students` com `excluidas`, `students` com `alunos`; com só `emails`, a lista vem resumida para escolher destinatários).

| Método e rota | Ação |
| --- | --- |
| `GET /api/admin/cargos` | Só owners. `areas` (id, nome, descrição), `cargos` (id, nome, permissoes, membros), `owners` e `administradores`. |
| `POST /api/admin/cargos` | Só owners. Cria com `nome` (até 60, sem repetir) e `permissoes` (lista de áreas). |
| `PATCH /api/admin/cargos/<id>` | Só owners. Muda `nome` e/ou `permissoes`. |
| `DELETE /api/admin/cargos/<id>` | Só owners. Apaga o cargo; quem tinha volta a ser aluno (`membros_afetados`). |

| Método e rota | Ação |
| --- | --- |
| `GET /api/admin/dashboard` | Retorna resumo, contas com `last_access`, simulados e contas autenticadas com atividade nos últimos dois minutos (`online_users`). |
| `POST /api/admin/users` | Cria uma conta com `nome`, `email`, `senha` (mínimo oito caracteres) e `is_admin` opcional. |
| `PATCH /api/admin/users/<id>` | Atualiza nome, email e/ou senha da conta. |
| `PATCH /api/admin/users/<id>/role` | Só owners. Recebe `{"cargo": "aluno" \| "admin" \| <id do cargo>}` (`{"is_admin": true/false}` ainda vale). Devolve `role` (`tipo`: `owner`, `admin`, `cargo` ou `aluno`). |
| `DELETE /api/admin/users/<id>` | `?simulados=manter` (padrão) ou `apagar`. Troca o nome por `userdeleted<id>`, tira email e senha, revoga as sessões e desassocia presenças. Com `manter`, os simulados ficam ligados ao identificador interno. |
| `GET /api/admin/apoio` | Configuração completa do apoio via Pix, como o público vê (`publico`) e uma prévia mesmo desligado (`previa`). |
| `PUT /api/admin/apoio` | Salva a configuração: `ativo`, `tipo_chave` (`cpf`, `cnpj`, `email`, `telefone`, `aleatoria`), `chave` (validada e normalizada; CPF/CNPJ com dígito verificador), `nome_recebedor` (até 25), `cidade` (até 15), `descricao_pix`, `valores` (até 8, de R$ 1 a R$ 9.999,99), `titulo`, `mensagem`, `texto_botao` e `locais` (`inicio`, `rodape`, `menu`). Mudar chave, nome, cidade ou ligar/desligar manda um email de aviso ao suporte. |
| `GET /api/admin/apoiadores` | Avisos de apoio ("Já fiz meu Pix"), pendentes primeiro, com `pendentes` e `email_configurado`. |
| `POST /api/admin/apoiadores/<id>/agradecer` | Envia o email de agradecimento (com a arte e a logo) e marca como agradecido. Já agradecido responde `409`, a menos que receba `{"reenviar": true}`. Falha no envio responde `503` e não marca. |
| `DELETE /api/admin/apoiadores/<id>` | Remove o aviso (ex.: Pix não encontrado no extrato). |
| `GET /api/admin/emails` | Modelos de email do site (id, nome, quem recebe, assunto), o email do admin e se o envio está configurado. |
| `GET /api/admin/emails/<id>/previa` | O modelo preenchido com dados de exemplo, em HTML com as imagens embutidas. |
| `POST /api/admin/emails/<id>/teste` | Envia o exemplo para `{"para": "email"}` (sem ele, para o email do próprio admin), com "[Teste]" no assunto (10 por minuto, 50 por dia). |
| `GET /api/admin/apoiadores/previa-email?nome=` | O email de agradecimento em HTML, com as imagens embutidas, para a prévia no painel. |
| `POST /api/admin/comunicados/previa` | "Escrever email": recebe `assunto`, `corpo` (texto com `**negrito**`, listas com `- `, `[link](https://...)`; sem HTML), `titulo`, `botao_texto`/`botao_url` (https) opcionais, `publico` (`todos` ou `selecionados` com `estudante_ids`) e `incluir_sem_avisos`. `{nome}` vira o primeiro nome de cada aluno. Devolve o HTML da prévia, `destinatarios`, `ignorados` (quem desligou os avisos) e a `cota` de 24 horas. |
| `POST /api/admin/comunicados/teste` | Manda a prévia para `para` (ou o email do admin), com "[Teste]" no assunto. |
| `POST /api/admin/comunicados` | Cria o envio com os mesmos campos e `confirmar_total` (o número de destinatários mostrado na prévia; se mudou, `409`). Cada aluno entra na fila (`comunicado_envio`). |
| `POST /api/admin/comunicados/<id>/lote` | Manda o próximo lote (até 10, uma conexão SMTP) e devolve o progresso e `situacao`: `continua`, `fim`, `limite` (bateu `AVISOS_LIMITE_24H`; `cota.libera_em` diz quando abre vaga) ou `503` se o servidor de email não respondeu (os que faltam voltam para a fila). O painel chama em sequência. |
| `POST /api/admin/comunicados/<id>/cancelar` | Tira da fila quem ainda não recebeu. |
| `GET /api/admin/comunicados` | Últimos 30 envios com contagens, a cota e se o email está configurado. |
| `DELETE /api/admin/users/<id>/history` | Apaga de vez todos os simulados e respostas do "revisar erros" da conta (estatísticas e erros pendentes somem junto); a conta continua ativa. Devolve `simulados_apagados` e `revisoes_apagadas`. |

Os emails do "Escrever email" saem um por aluno (ninguém vê o endereço de outro), assinados pelo suporte. Os enviados para **todos os alunos** pulam quem desligou "Receber avisos por email" e trazem no rodapé o motivo e o link "Parar de receber" (página `/avisos?t=<token>` do site, que usa `GET`/`POST /api/avisos`); o email também leva `List-Unsubscribe` de um clique para o Gmail. Para alunos escolhidos, quem desligou os avisos fica de fora, a menos que o admin marque `incluir_sem_avisos` (para assuntos da própria conta).

O painel impede excluir a própria conta ou remover/excluir o último administrador. Ao excluir uma conta, o registro interno fica como marcador para os simulados mantidos. Novas exclusões deixam de guardar o nome e email antigos, e o painel fica restrito ao identificador interno.

## Integração com o frontend

O cliente HTTP está em [`src/api/client.ts`](https://github.com/DanilloTeod/simu-oab/blob/main/src/api/client.ts). Ele chama o backend publicado em `https://danilloteod.pythonanywhere.com` para:

| Ação no frontend | Requisição |
| --- | --- |
| Cadastro | `POST /api/cadastro`, `POST /api/cadastro/confirmar` e `POST /api/cadastro/reenviar` |
| Login | `POST /api/login` |
| Renovar atividade da sessão autenticada | `POST /api/sessao/atividade` |
| Salvar resultado | `POST /api/simulados/salvar` |
| Consultar histórico | `GET /api/simulados/historico` |
| Revisar erros | `GET /api/revisao/erros` e `POST /api/revisao/salvar` |
| Registrar presença | `POST /api/presenca` |
| Reportar erro / suporte | `POST /api/suporte` |
| Painel administrativo | `GET /api/admin/dashboard` |

Após o login, o frontend guarda o JWT em `localStorage` na chave `token_oab` e o nome em `user_name`. Ao salvar um simulado, envia o JWT como `Bearer` e o objeto com `edition`, `total_questions`, `score` e `answers`. O frontend só tenta salvar o resultado quando encontra um token.

O JWT tem validade técnica de 8 horas e é renovado nas últimas 4 horas enquanto a sessão está ativa. A conta encerra a sessão após uma hora sem atividade. Requisições autenticadas e o endpoint `POST /api/sessao/atividade` atualizam a atividade; heartbeats automáticos de presença e consultas periódicas do painel não contam como interação.

No modo de desenvolvimento, o frontend usa `http://127.0.0.1:5000`; no build de produção, usa `https://danilloteod.pythonanywhere.com`. As questões continuam sendo carregadas separadamente pelo frontend a partir de `/data/questoes_oab_<edição>_tipo1.json`. O backend aceita as origens `http://localhost:5173`, `http://127.0.0.1:5173` e `https://simu-oab.vercel.app` por padrão. Defina `FRONTEND_ORIGINS` para sobrescrever a lista, usando origens completas separadas por vírgula.

## Painel administrativo e presença online

Configure `ADMIN_EMAILS` no ambiente do backend com os emails autorizados, separados por vírgula. Exemplo para ambiente local:

```dotenv
ADMIN_EMAILS=admin@example.com
```

O primeiro administrador deve estar entre esses emails, criar a própria conta e fazer login. O backend persiste a permissão no banco; contas configuradas em `ADMIN_EMAILS` não podem perder essa permissão enquanto permanecerem na variável. O painel retorna dados de estudantes somente para administradores.

O frontend visível envia um heartbeat a cada 30 segundos, ao abrir a página e ao retornar para ela. `POST /api/presenca` recebe um identificador UUID aleatório do navegador e, quando há login, associa a sessão ao estudante. O painel considera online quem teve atividade nos últimos dois minutos; estudantes autenticados são contados uma vez por aluno, e visitantes anônimos uma vez por sessão de navegador. A presença é persistida no banco do backend e registros inativos por mais de um dia são removidos em heartbeats posteriores. A hospedagem do frontend na Vercel não mantém esse contador: ela apenas envia os heartbeats para a API e consulta os totais.

## Deploy no PythonAnywhere

1. Clone o repositório para um diretório persistente, por exemplo `/home/SEU_USUARIO/simu-oab-backend`.
2. Crie o ambiente virtual compatível com a versão Python selecionada na Web tab e instale as dependências com `pip install -r requirements.txt`.
3. Crie a pasta de dados se necessário e configure as variáveis no arquivo WSGI (não versione os valores secretos):

   ```python
   import os
   os.environ["JWT_SECRET_KEY"] = "gere-uma-chave-secreta-forte"
   os.environ["ADMIN_EMAILS"] = "seu-email-de-admin@example.com"
   # Opcional: owners (aba Cargos). Sem ela, os emails de ADMIN_EMAILS são os owners.
   os.environ["OWNER_EMAILS"] = "seu-email-de-admin@example.com,outro-owner@example.com"
   os.environ["DATABASE_URL"] = "sqlite:////home/SEU_USUARIO/simu-oab-backend/instance/banco_dados.db"
   os.environ["FRONTEND_ORIGINS"] = "https://simu-oab.vercel.app"

   import sys
   project_home = "/home/SEU_USUARIO/simu-oab-backend"
   if project_home not in sys.path:
       sys.path.insert(0, project_home)
   from run import app as application
   ```

   No URL SQLite, quatro barras após `sqlite:` indicam caminho absoluto Unix. A pasta `instance` e o arquivo devem ficar em armazenamento persistente da conta; não use `/tmp` nem o diretório do ambiente virtual.
4. Na Web tab, escolha o ambiente virtual, salve a configuração WSGI e recarregue a aplicação.
5. Publique o frontend na Vercel. Em produção, o cliente usa `https://danilloteod.pythonanywhere.com`; o CORS precisa incluir a origem exata do domínio Vercel.
6. Abra o site publicado, faça login novamente com uma conta existente cujo email esteja em `ADMIN_EMAILS`. O botão **Admin** aparece na barra superior depois do login.

Se já existe um banco com dados no servidor, mantenha `DATABASE_URL` apontando exatamente para esse arquivo. Se estiver migrando um banco local, faça uma cópia de segurança e transfira o arquivo para o armazenamento persistente antes de apontar a aplicação para ele. Na inicialização, o backend adiciona as colunas administrativas necessárias às tabelas existentes; ainda assim, faça uma cópia de segurança antes do primeiro deploy.

## Testes

Instale `pip install -r requirements-dev.txt` e execute a suíte com:

```bash
python -m pytest -q
```

Os testes usam bancos SQLite temporários/em memória e cobrem login administrativo, autorização, gerenciamento e anonimização de contas, migração de esquema, histórico, presença online e salvamento de simulados.
Os testes de email usam configuração SMTP e Brevo fictícias definida no ambiente de teste e mocks; não enviam mensagens reais.
