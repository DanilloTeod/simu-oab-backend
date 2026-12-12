# Importação das questões autorais

Execute os comandos na raiz do backend. O importador usa apenas a biblioteca
padrão do Python. Leia os lotes e o manifesto em uma pasta privada.

    python scripts/importar_autorais.py --lotes <pasta-dos-lotes> --manifesto <manifesto.json> --dry-run
    python scripts/importar_autorais.py --lotes <pasta-dos-lotes> --manifesto <manifesto.json> --aplicar

O `--dry-run` é o padrão. O relatório JSON informa as novas questões válidas,
os registros já importados, o total e as rejeições por lote ou linha. A
importação é incremental e reaplicar os mesmos registros preserva o catálogo
byte a byte. Se um ID existente vier com conteúdo diferente, a alteração é
rejeitada. Use um novo identificador para uma nova questão.

Para lotes futuros, entregue um JSONL UTF-8 com um objeto de questão por linha.
Cada registro precisa do `hash_integridade` SHA-256 do JSON serializado em
UTF-8 com `json.dumps(registro, ensure_ascii=False, sort_keys=True)`, omitindo
`hash_integridade`, `_validacao` e `_arq`. Os hashes legados da R12 também são
aceitos quando conferem com o nome e a linha física originais dentro de um lote
verificado.

O manifesto deve relacionar exatamente os arquivos JSONL da pasta. Cada lote
informa o nome do arquivo, o número de linhas não vazias e o SHA-256 de seus
bytes originais. O `total_autorais` é a soma das contagens por lote. O
`CHECKPOINT.json` da R12 já tem esse formato.

    {
      "total_autorais": 10,
      "lotes": [
        {"arquivo": "LOTE-01.jsonl", "registros": 10, "sha256": "<64 caracteres hexadecimais>"}
      ]
    }

O catálogo `app/data/questoes_autorais.json` é armazenado somente no backend.
O importador preserva o estado `AGUARDANDO_REVISAO_INDEPENDENTE` e inclui
enunciado, alternativas, gabarito comentado e referências. A saída contém
apenas os campos de produto. Mantenha lotes, manifestos, catálogo e backups
em armazenamento privado. O Git ignora o catálogo derivado e seus backups.

Se houver rejeições, a aplicação é bloqueada por padrão. Inspecione o relatório
e corrija a origem em um novo lote antes de tentar de novo. Para aplicar apenas
os registros verificados dos lotes íntegros, use `--permitir-parcial` junto com
`--aplicar`. O processo ainda sai com código 1 e relaciona as rejeições. Um
lote com SHA-256 divergente, codificação inválida ou contagem incorreta fica
inteiramente isolado. Falhas de formato do manifesto impedem a execução.

## Rollback do catálogo

A cada alteração, o importador emite o nome de um backup em
`app/data/.questoes-autorais-backups/` e só então substitui o catálogo.

    python scripts/importar_autorais.py --rollback <nome-do-backup.json>

O rollback verifica a integridade do backup e restaura os bytes da versão
anterior se o catálogo atual corresponder à versão instalada por aquela
importação. Para desfazer importações sucessivas, restaure da mais recente para
a mais antiga. Quando a primeira importação criou o catálogo, restaurar o
estado inicial remove o catálogo. Repetir a restauração é idempotente. Essas
operações atuam exclusivamente nos arquivos do catálogo autoral.

## Migração e rollback do esquema SQLite

A inicialização do Flask cria a tabela aditiva `sessao_inedita`. Para aplicar
ou reverter explicitamente em uma cópia do banco SQLite, informe o arquivo
existente ao script e execute a partir da raiz do backend.

    python scripts/migrar_ineditas.py migrar <banco-sqlite>
    python scripts/migrar_ineditas.py reverter <banco-sqlite>

O comando `reverter` remove a tabela quando ela está vazia e preserva as
tabelas legadas. Se houver sessões, ele encerra com erro para conservar o
histórico. Nesse caso, preserve a tabela aditiva e reponha a versão desejada
do catálogo pelo rollback descrito acima. A versão anterior do backend pode
continuar usando suas tabelas legadas com a tabela de inéditas presente.
