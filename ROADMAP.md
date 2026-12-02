# Roadmap

O Isogloss funciona como MVP pessoal: temas de exploração conferidos nos livros, percursos por lições, escuta, fala, ditado, memória por evidências e balanço das sessões e pontos das lições (Fases 0 a 14). A próxima etapa é **mostrar o produto para outras pessoas e divulgá-lo**. Este documento registra as decisões e as fases aprovadas para isso.

## Decisões

| Assunto | Decisão |
| --- | --- |
| Língua da interface | Inglês por padrão, com português e espanhol. A língua em que o tutor explica e traduz (língua de apoio) segue a da interface, e pode ser trocada à parte. |
| Conteúdo | A biblioteca pessoal de cada um é só para uso pessoal: o conteúdo dela nunca entra no produto público, em demos, vídeos ou capturas de tela. O produto público traz o **Language-DB-V1**, uma coleção montada só com fontes abertas, com licença e atribuição por item. Cada pessoa pode conectar a própria biblioteca, que fica só na máquina dela, como hoje. |
| Busca | Busca vetorial local (embeddings) para achar o conteúdo pelo significado. A conferência continua exata, sobre o texto: o modelo propõe, o código confere, e cada exemplo continua com a fonte e o lugar de onde veio. |
| Nome | **Isogloss** (até o lançamento, Atlas Linguístico): a linha que um atlas linguístico desenha onde um traço da língua muda. O nome se diz igual em inglês, português e espanhol, e não disputa a busca com outro app de línguas. O comando é `isogloss` (o `atlas` continua valendo); os nomes internos ficam: o pacote `atlas`, as variáveis `ATLAS_*`, o banco `data/atlas.db` e a pasta `atlas-linguistico-pessoal/`. |
| Distribuição | Primeiro local e de código aberto: tudo roda no computador da pessoa. Um demo hospedado pode vir depois, só com o Language-DB-V1. |
| Design | Nova interface explorada no Claude Design, a partir do prompt em [docs/design/claude-design-prompt.md](docs/design/claude-design-prompt.md). |
| Árvore de habilidades | Entra mais adiante, como um mapa de conhecimento: fenômenos e habilidades ligados por pré-requisitos, com o estado de cada um vindo das evidências da memória. Sem bloqueios, pontos ou níveis: todo nó fica aberto, e o estudante começa por onde quiser. O design dela já entra na proposta da Fase 18. |

Os princípios do briefing ([docs/design/briefing-inicial.md](docs/design/briefing-inicial.md)) continuam valendo: curiosidade em vez de gamificação, sessões curtas, nenhuma nota global sem evidência, o histórico acessível sem virar painel.

## Fases

| Fase | Nome | Em resumo |
| --- | --- | --- |
| 14 | Pontos da lição | concluída |
| 15 | Interface em três línguas | concluída |
| 16 | Language-DB-V1 | concluída |
| 17 | Busca semântica | concluída |
| 18 | Nova interface | concluída |
| 19 | Instalação e primeiro uso | concluída |
| 20 | Lançamento | em andamento: repositório publicado (github.com/grunobuide/isogloss), com a página e as Discussions; faltam o vídeo e a divulgação |
| 21 | Mapa de conhecimento | concluída |

A Fase 17 é independente da 15 e da 16 e pode ser antecipada como experimento, logo depois da 14: medir a busca vetorial nas páginas da biblioteca pessoal (uso pessoal) antes de montar o Language-DB-V1 sobre ela.

### 14. Pontos da lição (concluída)

O modelo lista as seções de gramática, de uso e de pronúncia de uma lição; o código confere o título e os exemplos nas páginas; um ponto de gramática vira um tema de exploração. Descrita no item 19 do [guia](docs/guia.md).

### 15. Interface em três línguas (concluída)

Inglês por padrão, português e espanhol, nas telas e nas mensagens do servidor; o tutor explica e traduz na língua de apoio, e o que ele já fez é traduzido pela fila ao trocar de língua, guardado ao lado do original. Descrita no item 21 do [guia](docs/guia.md).

### 16. Language-DB-V1 (concluída)

Uma coleção pública, separada da biblioteca pessoal, montada só com fontes abertas: artigos de gramática da Wikipédia em revisões fixas (as explicações), as frases do Tatoeba e as do Universal Dependencies (o uso, em frases inteiras com tradução). Download conferido por somas fixadas, montagem em segundos, cada exemplo citando o item, o autor e a licença. Descrita no item 22 do [guia](docs/guia.md).

As candidatas para as línguas piloto (árabe e norueguês), com a licença conferida:

| Fonte | O que traz | Licença | Situação |
| --- | --- | --- | --- |
| Wikipédia (inglês) | artigos de gramática, em revisões fixas | CC BY-SA 4.0 | dentro: 12 artigos; fora: os de várias línguas misturadas (o V2 word order) |
| Tatoeba | frases com tradução | CC BY 2.0 FR | dentro: o bokmål e o árabe, com inglês, português e espanhol |
| Universal Dependencies | frases analisadas | varia por treebank | dentro: o bokmål NDT (CC BY-SA 4.0) e o árabe PUD (CC BY-SA 3.0); fora: o PADT (CC BY-NC-SA, não comercial) |
| Wiktionary | tabelas de flexão (plurais, conjugações) | CC BY-SA | a seguir |
| Mozilla Common Voice | frases gravadas | CC0 | a seguir: o download exige aceitar termos com uma conta |
| Språkbanken (Biblioteca Nacional da Noruega) | recursos do norueguês | abertas, por recurso | a seguir |
| Gramáticas em domínio público | explicações e paradigmas (por exemplo, a gramática árabe de Wright) | domínio público | a seguir |

- Modelo de dados: uma fonte genérica (coleção, item, licença, atribuição, endereço) ao lado dos livros. A citação passa a ser, por exemplo, "Language-DB-V1 · Tatoeba nº 12345 · autor · CC BY 2.0 FR". Feito: os materiais da coleção (`origin = 'ldb'`), os itens com o trecho de cada um na página e o exemplo ligado ao item em que foi achado.
- Ingestão reproduzível: scripts que baixam versões fixas de cada fonte, com somas de verificação. O Language-DB-V1 não contém nada da biblioteca pessoal. Feito: `isogloss ldb fetch | build | status`, com `server/atlas/ldb/lock.json`.
- Temas montados a partir do Language-DB-V1, com a mesma conferência dos livros. Feito: as explicações nos artigos e, depois, uma rodada de uso nas frases.
- Questão em aberto: percursos progressivos sem livro de curso (textos graduados a partir de fontes abertas).

### 17. Busca semântica (concluída)

- Embeddings multilíngues locais (por exemplo, bge-m3 ou multilingual-e5), com o índice no próprio SQLite (sqlite-vec) ou em LanceDB, sobre as páginas dos livros e os itens do Language-DB-V1.
- Usos: montar temas ("plural fracto" acha "broken plural" sem depender do modelo), Perguntar aos livros, ligar pontos de lição a temas, entender o tema escrito na Home.
- Medição antes de trocar: comparar com a busca atual (FTS) nos temas existentes, em páginas achadas, exemplos conferidos e tempo. A busca vetorial só entra onde melhorar.
- A conferência continua exata: achar pelo significado, conferir pelo texto.
- Primeira medição feita (bge-m3 no Ollama, norueguês e árabe): [docs/experiments/busca-semantica.md](docs/experiments/busca-semantica.md). No árabe, a pergunta em português acha o capítulo certo em 95% dos casos sem o modelo, contra 10% da busca exata; com o termo em inglês, a híbrida é a melhor nas duas línguas.
- Integrada na montagem dos temas e em Perguntar aos livros, com o índice de cada língua feito sob demanda pela fila (item 20 do [guia](docs/guia.md)).
- Também na Home e nos pontos de lição: dois textos tratam do mesmo assunto quando a busca de um cai nas páginas do outro (os exemplos de um tema, a seção de um ponto). A semelhança entre as frases sozinha não separa fenômenos vizinhos; a medição está no mesmo relatório.
- O Language-DB-V1 entra no índice pelos artigos (as explicações); as frases ficam de fora, porque são achadas pela forma exata.

### 18. Nova interface (concluída)

A direção Marginalia do Claude Design (a sala de leitura, refinada, com a legenda de um levantamento linguístico): tokens de cor e de tipo (serifa só para a língua estudada, com a árabe à parte), os componentes (botões, controle segmentado, chips de fonte, estados de evidência, marcas nas palavras, vozes do tutor e do estudante) e todas as telas, em claro e escuro, no celular e no computador, com os textos nas três línguas. Descrita no item 23 do [guia](docs/guia.md). O mapa de conhecimento (Fase 21) já está desenhado e entra como mais um item da navegação.

### 19. Instalação e primeiro uso (concluída)

Um comando, `uv run --directory server isogloss start`: o uv instala o Python e as dependências, e o servidor entrega a API e as telas no mesmo endereço (sem Node.js, sem etapa de build) e abre o navegador. Escolhemos o uv em vez do Docker Compose: roda igual no Windows, no macOS e no Linux, enxerga o Ollama e a placa de vídeo da máquina sem configuração e guarda os dados em `data/`, à vista. As bibliotecas da NVIDIA viraram opcionais (`--extra gpu`): sem elas, a fala roda na CPU. O servidor só atende pedidos endereçados a `localhost`.

O assistente da primeira vez tem cinco passos: a língua da interface, as línguas para estudar, o tutor (o Ollama, que ele procura e testa, ou uma chave, gravada em `server/.env`), a pasta dos livros (opcional, catalogada e extraída em segundo plano) e o Language-DB-V1, baixado e montado na primeira vez. Descrito no [guia](docs/guia.md), em "Instalar e abrir".

### 20. Lançamento (em andamento)

- Revisar o repositório antes de abri-lo: nada da biblioteca pessoal no histórico, nos testes, nos READMEs ou nas capturas. Feito nos arquivos: as regras do catálogo, que descreviam as pastas da biblioteca pessoal, saíram do repositório para `data/rules.toml` (de cada máquina, fora do git; `ATLAS_RULES_FILE`), com o modelo em `server/atlas/catalog/rules.example.toml`; os testes usam coleções e livros inventados (`server/tests/rules.toml`); o guia em português (`docs/guia.md`) e os comentários não citam livros nem pastas. O histórico também: a versão pública começa num histórico novo, com um único commit a partir da árvore revisada, e com o endereço `noreply` do GitHub como e-mail do autor.
- Escolher a licença do código. Feito: AGPL-3.0 ou posterior, a mesma do PyMuPDF (`LICENSE`, `pyproject.toml` e `package.json`).
- README e documentação em inglês; uma página de apresentação. Feito: `README.md`, `CONTRIBUTING.md` e `docs/index.html` (para o GitHub Pages, a partir de `docs/`), com capturas em `docs/img` feitas num banco só com o Language-DB-V1.
- Publicar. Feito em 30/11/2026: o repositório público [github.com/grunobuide/isogloss](https://github.com/grunobuide/isogloss) recebeu só o ramo `main` (o histórico anterior fica só nesta máquina), com a página no GitHub Pages ([grunobuide.github.io/isogloss](https://grunobuide.github.io/isogloss/), servida de `docs/` sem Jekyll) e as Discussions abertas. Antes, as capturas foram refeitas (as antigas não tinham o Mapa e somavam nas fontes exemplos postos de lado) e o exemplo da página trocou *maktaba*, cujo plural comum é o regular *maktabāt*, por *masjid* (*masājid*).
- Um vídeo de 2 a 3 minutos com uma sessão real, só com conteúdo do Language-DB-V1. O roteiro está em `docs/launch/video.md`.
- Um canal para receber retorno: os modelos de issue em `.github/ISSUE_TEMPLATE` (erro e relato de estudo) e as Discussions do GitHub. Onde mostrar: comunidades de poliglotas e linguistas, r/languagelearning, Show HN; rascunhos em `docs/launch/posts.md`.
- Visto na preparação: um tema montado pelo modelo local de 9B só com o Language-DB-V1 ("Plural fracto") trouxe plurais regulares femininos rotulados como fractos, e a conferência dos vizinhos não os pôs de lado: na tabela da Wikipédia, a classe vem depois da forma ("maktabāt | (8) sound feminine plural"), e a seção só olhava o termo antes dela. A conferência agora lê também essa marca, na célula seguinte ou entre parênteses (guia, item 17): no tema do Language-DB-V1 saíram os quatro plurais regulares, e nos temas montados com livros nada mudou. Ainda passa um singular que a página só marca com a classe ("ʼadnā | (6) invariable -ā"), sem um termo do tema ou de um vizinho. A tradução para a língua de apoio agora percebe quando o modelo devolve os textos sem traduzir: pede de novo uma vez e, se vier igual, deixa o tema para a próxima vez.
- Ensaio do vídeo, numa cópia do banco só com o Language-DB-V1 e o modelo local de 9B, do Hoje ao Mapa: sugestão, montagem, página do tema, leitor com a licença, investigação com dica, encerramento com uma correção, Memória e Mapa, sem erros no console. O ensaio achou e corrigiu:
  - nove formas verbais ("Form I–X") no "Plural fracto", vindas de duas rotas. O termo de busca "أفعال" (um padrão de plural, mas também "verbos") achava uma tabela de verbos num artigo em inglês: um termo de uma só palavra na escrita da língua agora é tratado como forma, e só busca nos livros que explicam na própria língua. A busca pelo significado trazia a mesma página sem a palavra "plural": a conferência ganhou o **Nome**, que põe de lado o exemplo de uma página que não nomeia o tema nem um vizinho (corpus de frases fora). Na cópia, 11 dos 25 exemplos saíram e ficaram 14 plurais; no banco com os livros, nenhum dos 94 exemplos conferidos sairia por essa regra;
  - uma raiz com hífens ("d-n-w") oferecida como forma relacionada: agora não entra;
  - as contagens (livros e exemplos do tema, fontes, trechos da descoberta) e as páginas do tutor somavam também os exemplos postos de lado: um livro cujos exemplos saíram todos continuava nas fontes. Agora contam só os exemplos à vista;
  - os chips de capítulo e de fonte do tutor mostravam o cadeado mesmo para o Language-DB-V1: agora mostram o ícone da base aberta.

  Uma das pistas do 9B trazia a forma que o teste pedia para prever ("ʼayyām"). As pistas agora são conferidas ao começar a investigação: sai a que traz uma forma a prever, com a mesma conferência da previsão (guia, item 7). Nos cinco temas com investigação nos dois bancos, nenhuma das 20 pistas sairia. Ficam para o modelo: o 9B ainda junta pares fracos ("dunan" com "ʼadnā") e adianta a regra no resumo do tema. Para gravar, o modelo da nuvem recomendado no roteiro.
- Depois de publicar: os pares. A distância entre a forma e a forma relacionada na página não separa os pares errados (o certo *ʻabīd* ← *ʻabd* está a 89 caracteres; o errado *dunan* ← *ʼadānin*, a 45), e ficou como está. O que se mediu foi outro erro: no tema de verbo em segunda posição do Language-DB-V1, o modelo dava como par de cada frase um pedaço dela ou um pronome solto ("I dag spiser jeg fisk" ← "I dag"), e o teste pedia a frase a partir disso. O par agora só vale se as duas formas têm o mesmo tamanho, com uma palavra de diferença no máximo (guia, item 17): saíram 27 dos 43 pares desse tema e 26 dos 74 dos temas montados com livros, todos do mesmo tipo e num tema de ordem das palavras do alemão. Continuam no tema norueguês exemplos que não são do tema e cujo par é coerente (compostos como "Smør brød" ← "Smørbrød", verbos soltos como "sitter" ← "sitte"): é um problema de pertinência, não de par.
- Depois de publicar: a pertinência nos temas de frases. Os compostos e os verbos soltos do tema norueguês passavam pelas conferências: os compostos vêm no alto de uma página que só nomeia o tema mais de 800 caracteres adiante, sem nenhum termo antes, e os verbos vêm de frases do Tatoeba, que não precisam nomear o tema. Duas conferências novas (guia, item 17): **Adiante** (a forma antes de tudo o que a página nomeia, a 600 caracteres ou mais do primeiro termo, sem termo no fim da página anterior) pôs de lado os 8 compostos, e **Palavra só** (num tema de frases, um exemplo de uma palavra), os 9 verbos e 6 palavras num tema de ordem das palavras do alemão. Medido nos dois bancos, com o alcance dos temas dos livros calculado pelo modelo local numa cópia: nenhum exemplo do árabe ou do russo saiu, e ficam as frases perto do termo ("Hun sang utrolig høyt", a 240 caracteres de "the V2 rule") e os plurais logo antes dele (a 14 e 66). Ler o fim da página anterior também numa página que nomeia alguma coisa foi testado e não ficou: punha de lado um plural fracto do alto de uma página que abre uma seção nova.

### 21. Mapa de conhecimento (concluída)

A tela **Mapa** (`#/mapa`), desenhada a partir da proposta da Fase 18. Os nós são os temas de exploração, as lições dos livros de curso seguidos e os pontos delas, e as competências do perfil. As ligações são só as que o código já conhece: os passos dos percursos de tema (base → tema → extensão), a ordem das lições e os pontos de cada lição. O estado de cada nó vem da memória, com as sessões que o sustentam; o que ainda não foi visto (um passo ou uma lição ainda não montados, um ponto de uma lição não lida, uma competência sem respostas) aparece como "perto". A competência segue a regra dos temas sobre as respostas de todos os temas da língua. Sem bloqueios, pontos, níveis ou sequências: todo nó abre. Para centenas de nós: foco numa língua ou num percurso, busca, aproximação (de longe, só os marcadores), minimapa, teclado e, no celular, a lista. Descrito no [guia](docs/guia.md), item 24.
