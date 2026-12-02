# Isogloss: guia em português

*A página principal, em inglês, é o [README](../README.md). Este guia descreve cada parte do Isogloss em detalhe, na ordem em que foram feitas.*

Plataforma para aprender línguas como um linguista: liga a coleção aberta Language-DB-V1 e, se você quiser, a sua própria biblioteca de materiais didáticos a um tutor de IA socrático, com cada exemplo conferido na fonte. Tudo roda no seu computador. O briefing de UX está em [design/briefing-inicial.md](design/briefing-inicial.md).

```text
isogloss/
├── server/                     # Backend Python (FastAPI + SQLite)
│   ├── atlas/catalog/          # Varredura da biblioteca, classificação e consultas
│   │   ├── languages.toml      # Línguas (nome, endônimo, escrita, direção, piloto)
│   │   └── rules.example.toml  # Modelo das regras de classificação por caminho (as desta máquina ficam em data/rules.toml)
│   ├── atlas/content/          # Extração de texto, busca nas páginas (exata e semântica), OCR, áudio e fala (locais)
│   ├── atlas/learn/            # Temas (com a conferência da pertinência dos exemplos), percursos (de um livro de curso ou a partir de um tema), lições e os pontos delas, exercícios, escuta (dos temas e das lições, com o ditado), fala, memória (FSRS), mapa de conhecimento, sessões (investigação e leitura), balanço, perfil das línguas, planejamento da sessão, do que trata um pedido (pelo significado)
│   ├── atlas/api/              # Rotas HTTP por domínio: biblioteca, temas, sessões, percursos, plano da sessão, fala, IA, configurações, Language-DB-V1, assistente da primeira vez; o mesmo servidor entrega as telas
│   ├── atlas/firstrun.py       # Assistente da primeira vez: línguas, tutor (as chaves em server/.env, por envfile.py), biblioteca, Language-DB-V1
│   ├── atlas/ai/               # Provedores de IA (chaves só no servidor) e prompts do tutor
│   ├── atlas/ldb/              # Language-DB-V1: fontes abertas (Wikipédia, Tatoeba, UD), download conferido (lock.json) e montagem
│   ├── atlas/jobs.py           # Fila de tarefas persistente (no banco), em duas raias
│   ├── atlas/tasks.py          # As tarefas da fila: varredura, extração, montagem de tema, preparação de lição, pontos de uma lição, índice de busca semântica, plano de percurso, conferência de um tema, escuta, áudio de uma lição, balanço
│   └── tests/
├── atlas-linguistico-pessoal/  # Frontend (Vite, ES Modules, Tailwind)
└── data/                       # Gerado, fora do git: atlas.db, vectors.sqlite, cache de áudio, modelo de fala, fontes do Language-DB-V1 (ldb/)
```

## Instalar e abrir

Requer [git](https://git-scm.com) e [uv](https://docs.astral.sh/uv/getting-started/installation/) (que instala o Python sozinho). Para o tutor rodar no seu computador, o [Ollama](https://ollama.com/download); para recortar os trechos de áudio, o [ffmpeg](https://ffmpeg.org). Não precisa de Node.js nem de placa de vídeo.

```bash
git clone <endereço do repositório> isogloss && cd isogloss
uv run --directory server isogloss start
```

Na primeira vez, o `uv` instala as dependências, e o `isogloss start` sobe o servidor em http://127.0.0.1:8000 e abre o navegador nele. Um banco novo começa pelo **assistente da primeira vez**, em cinco passos:

1. **Interface**: inglês, português ou espanhol.
2. **Línguas para estudar**: as que têm material da coleção aberta (por ora, árabe e norueguês) aparecem primeiro; as outras usam os seus livros. As escolhidas passam na frente na Biblioteca, decidem as línguas da configuração de sessão e aparecem em "Suas línguas" na Home.
3. **Tutor**: o Ollama neste computador (o assistente diz se ele responde e quais modelos tem; o recomendado, `qwen3.5:9b-q4_K_M`, tem cerca de 6 GB e roda sem placa de vídeo, mais devagar), uma chave da Anthropic, do Gemini ou de um servidor compatível com a OpenAI, ou nenhum modelo por enquanto. **Guardar e testar** faz uma pergunta curta ao tutor. As chaves vão para `server/.env`, nunca para o banco, e não voltam ao navegador.
4. **Seus livros** (opcional): uma pasta deste computador; o Isogloss cataloga em segundo plano e extrai o texto dos livros das línguas escolhidas. Sem uma regra em `data/rules.toml` para a pasta, a língua de cada livro vem do nome da pasta ou do arquivo ("German Course", "Deutsch Grammatik", "Norwegian for Beginners").
5. **Coleção aberta**: baixa as fontes do Language-DB-V1 (cerca de 70 MB) e monta no banco, conferindo cada arquivo pela soma fixada em `server/atlas/ldb/lock.json`. Um arquivo que mudou na fonte (o Tatoeba refaz os exports toda semana) entra com a soma nova em `data/ldb/lock.json`, desta instalação, sem tocar no do repositório.

Tudo pode ser trocado depois em **Configurações**, que também reabre o assistente. Uma instalação de antes do assistente (com livros, temas ou sessões) não passa por ele.

- **A fala** (escuta, ditado, leitura em voz alta) usa o faster-whisper na CPU; o modelo (cerca de 1,6 GB) é baixado na primeira vez que ela é usada. Com uma placa NVIDIA, `uv run --directory server --extra gpu isogloss start` instala também o cuBLAS e o cuDNN (cerca de 1 GB) e a fala roda na placa.
- **Endereço**: `isogloss start --port 8080`, `--no-browser`. O servidor só atende pedidos endereçados a `localhost`/`127.0.0.1`; para usá-lo de outra máquina da rede, suba com `--host 0.0.0.0` e liste os nomes em `ATLAS_ALLOWED_HOSTS`.
- **Onde ficam as coisas**: o banco, os índices, o áudio e as fontes baixadas em `data/` (fora do git); as chaves em `server/.env` (ver `server/.env.example`); a pasta da biblioteca, no banco (ou em `ATLAS_LIBRARY_ROOT`, que vence).

## Desenvolvimento

`isogloss start` entrega as telas como estão no código (módulos do navegador, sem etapa de build). Para mexer nelas com o Vite e para os comandos de cada etapa:

1. Configure o servidor, se quiser chaves ou endereços fora do padrão (o assistente grava as chaves por você):
   ```bash
   cp server/.env.example server/.env
   ```

2. Catalogue a biblioteca (incremental: só reanalisa arquivos que mudaram):
   ```bash
   uv run --directory server isogloss scan
   ```
   `isogloss stats` mostra o resumo. A varredura também pode ser disparada pela tela Biblioteca ("Atualizar catálogo").

3. Suba a API (porta 8000):
   ```bash
   uv run --directory server isogloss serve
   ```

4. Suba a interface pelo Vite (porta 5173, com proxy de `/api` para a API; requer Node.js), ou abra direto http://127.0.0.1:8000, que o servidor entrega:
   ```bash
   npm --prefix atlas-linguistico-pessoal run dev
   ```

5. Extraia o texto dos livros (padrão: línguas piloto; `--lang`, `--id` ou `--all` para escolher):
   ```bash
   uv run --directory server isogloss extract
   ```
   O texto fica pesquisável em **Biblioteca → Buscar nos livros** (busca por trecho de palavra, em qualquer escrita) e cada página abre no leitor ao lado da imagem original.

6. Monte um tema: na Home, escolha a língua e escreva o fenômeno no campo **Tema** ("plural fracto", "verbo em segunda posição"); se ainda não há tema sobre isso, a proposta é **Montar e investigar** (veja o item 14). O tutor planeja a busca, escolhe páginas dos livros, transcreve com o modelo de visão as que têm a escrita ilegível no PDF, extrai exemplos e prepara uma investigação socrática e exercícios. Cada exemplo só entra se a forma for encontrada no texto da página, e guarda livro e página; um exemplo de um fenômeno vizinho fica de lado (veja o item 17). Também pela linha de comando:
   ```bash
   uv run --directory server isogloss topic new --lang ara "plural fracto"
   uv run --directory server isogloss topic show 1
   ```
   `isogloss topic more ID` consulta mais páginas sem repetir as já lidas. Montar temas exige um provedor de IA real (não o mock).

7. Pratique e revise. Cada exemplo praticado vira um cartão de revisão espaçada (FSRS-5, pesos padrão), com notas tiradas das próprias respostas: de primeira, com pista, ou errou/desistiu. A **Memória** mostra o estado de cada tema e as sessões que o sustentam:

   | Estado | Evidência |
   | --- | --- |
   | Apresentado | tema montado, sem respostas |
   | Praticado com auxílio | hipóteses, leituras ou exercícios, ainda sem acertos independentes suficientes |
   | Demonstrado | 3 exemplos do fenômeno acertados de primeira, sem pista |
   | Recuperado após intervalo | 3 exemplos acertados de primeira depois de pelo menos um dia sem vê-los |

   **Revisar** junta os exemplos vencidos de todos os temas. Durante a investigação, o tutor lê as páginas de onde vêm os exemplos e cita livro e página; na página do tema, **Perguntar aos livros** responde dúvidas a partir das páginas consultadas.

   A investigação vive no servidor: cada pista aberta, resposta e retorno do tutor é gravado na hora (a resposta antes mesmo de o tutor ser consultado, e o rascunho ainda não enviado fica no navegador). Recarregar, fechar a aba ou clicar em **Pausar** não perde nada; a página do tema passa a mostrar **Retomar a investigação · etapa N de M** e **Recomeçar**, e a Home, **Continuar**. Há uma investigação aberta por tema; encerrar uma sem nenhuma resposta a descarta.

   As pistas são do tutor, mas o código as confere antes de a investigação começar: no teste, você vê as formas de base e prevê as do livro, e uma pista que traz uma dessas formas ("o plural de yawm é ʼayyām") sai, em qualquer etapa. A conferência é a mesma da previsão: se a pista, escrita como resposta, contaria como acerto, ela entregaria a resposta.

8. Ouça as gravações dos cursos. As faixas ficam onde estão, soltas ou dentro dos `.rar`/`.zip` que acompanham os livros. O Isogloss as lista com o `tar.exe` do Windows (bsdtar, que lê RAR e ZIP) e extrai cada faixa só quando ela é tocada, para `data/audio`; APE e WMA são convertidos com o ffmpeg. Cada página é ligada às faixas por uma de duas bases, mostradas ao estudante:

   | Base | Quando |
   | --- | --- |
   | A página indica | o texto cita a faixa ("CD 1, Track 4", "CD1, TR2") |
   | Lição | a página pertence à lição N (pelo sumário ou pelos cabeçalhos "Unit 3", "LESSON THREE") e o nome do arquivo traz a lição N |

   O leitor mostra as faixas da página e a lista completa do livro; a página do tema marca com ♪ os exemplos que têm gravação; na prática, a resposta vem com as faixas da lição. Para listar as faixas antes de abrir os livros:
   ```bash
   uv run --directory server isogloss audio            # línguas piloto; --lang, --all, --id N
   ```
   Faixas com nome em escrita fora da página de código do Windows (cirílico, por exemplo) não podem ser lidas pelo bsdtar; o material mostra o aviso.

9. Novas línguas: na Home, as línguas com livros de texto ainda não lidos aparecem em **Preparar**. Preparar extrai o texto desses livros (o mesmo que `isogloss extract --lang CÓDIGO`); depois disso a língua aceita temas, com as mesmas garantias de livro e página. Livros escaneados entram pelo OCR do leitor. Em línguas de escrita latina, conferir a página não basta ("likes" está mesmo na página de uma gramática de alemão escrita em inglês). Por isso, um filtro local descarta exemplos cujas palavras são tão frequentes no texto latino dos livros de línguas de outra escrita (quase todo inglês) quanto nos livros da língua-alvo.

10. Escuta: na página do tema, **Preparar escuta** transcreve com o Whisper local (faster-whisper, `large-v3-turbo` na GPU) as faixas ligadas às páginas dos exemplos (sem ligação, todas as faixas do livro) e procura cada forma nas palavras reconhecidas: primeiro nessas faixas, depois nas outras do livro e, por fim, nas gravações já transcritas de outros livros da língua. Cada fala, separada pelas pausas, é transcrita à parte, porque numa janela com narração em inglês e palavras árabes o Whisper pula o árabe. A comparação ignora vogais curtas e o artigo no árabe e é estrita em formas curtas: no árabe sem vogais, singular e plural fracto podem diferir por uma letra, e كتب tanto pode ser *kutub* quanto *kataba*. Onde a forma é achada, o exemplo ganha ▶ com o trecho da gravação, e a prática passa a ter **escuta**: ouvir o trecho e escrever a forma (vale a resposta que contém a forma, já que o trecho pode trazer uma palavra vizinha), com pista no primeiro erro. A escuta registra prática, mas não conta como evidência de domínio em temas com pares de formas ou traços (só transformar e classificar contam). O trecho é um indício: na correção aparece o que o reconhecimento ouviu, e **O trecho não tem essa forma** o descarta. As transcrições ficam no banco, valem para todos os temas e só são refeitas se o arquivo mudar. Também pela linha de comando:
   ```bash
   uv run --directory server isogloss listen 1      # id do tema; --force transcreve de novo
   ```
   O modelo (~1,6 GB) é baixado na primeira vez para `data/models`; cuBLAS e cuDNN vêm dos pacotes `nvidia-*` do servidor. Sem GPU, roda na CPU (`ATLAS_ASR_DEVICE`), bem mais devagar.

11. Encerramento: ao concluir ou interromper uma investigação, o tutor faz o balanço da sessão a partir das suas respostas e das pistas que você abriu:

   | Parte | O que entra |
   | --- | --- |
   | O que a sessão trabalhou | aspectos do fenômeno que apareceram |
   | Você formulou | ideias que estão nas suas respostas, cada uma com o trecho que você escreveu (o servidor confere que o trecho está na resposta; sem ele, a ideia vai para "apresentado") e "com pista" quando você abriu pistas na etapa |
   | Apresentado, ainda não formulado por você | o que veio de uma pista, do retorno do tutor ou da síntese do livro |
   | Dificuldades observadas | o que as respostas mostram |

   As previsões da etapa de teste não ficam a cargo do modelo: cada forma do livro é conferida na sua resposta, como nos exercícios, e vira "você previu … como no livro" ou "o livro traz …; a sua previsão foi outra". Cada item tem **corrigir**; as correções voltam ao tutor nos balanços e nos retornos seguintes do tema. O balanço é uma tarefa da fila: a tela de encerramento mostra se ele está na fila (e atrás de quê) e aparece sozinha quando ele fica pronto; **Encerrar sem balanço** tira-o da fila. Uma dificuldade proposta pelo modelo que cite uma forma já conferida com o livro (prevista certa ou errada) é descartada, porque a conferência já diz o que houve. O balanço sugere a próxima atividade pelo estado do tema na memória, mas não conta como evidência: o mapa continua vindo dos exercícios. Sem modelo configurado, a sessão fica registrada sem balanço. Um modelo pequeno (qwen3.5 9B) às vezes atribui a você uma ideia do tutor; para isso serve o **corrigir**.

12. Perfil da língua (em **Suas línguas**, na Home, ou pelo nome da língua no tema e na Memória): seus objetivos e interesses (o tutor os lê nos balanços), o que retomar, os percursos, os temas com o estado de cada um, as competências observadas (análise, formas, escuta (com as linhas do ditado, veja o item 18), significado: quantas respostas, de primeira, com pista, a rever; leitura e escrita: quantas respostas abertas, em quantas leituras; fala: formas ditas e linhas lidas em voz alta, veja o item 15; sem nível geral), o histórico de sessões de todos os temas e os livros de onde vêm os exemplos.

13. Percursos (aprendizagem progressiva): em **Percursos**, escolha a língua e um livro de curso para seguir lição por lição. Entram os livros cujas lições o Isogloss acha pelo sumário ou pelos cabeçalhos ("Lesson 3", "Leksjon 3"), com pelo menos 3 lições de 3 páginas ou mais. **Preparar a lição** é uma tarefa da fila e exige um modelo real. O modelo copia das páginas da lição os textos de leitura e os diálogos, linha a linha, e o vocabulário; o código confere tudo:

   | Regra | O que fica de fora |
   | --- | --- |
   | Cada linha precisa estar no texto das páginas | linhas inventadas ou corrigidas |
   | Um texto precisa de 2 linhas ou mais, com ao menos 60% das devolvidas achadas | textos montados pelo modelo |
   | Filtro de metalinguagem | linhas em inglês (instruções, traduções do livro) |
   | Cada palavra do vocabulário precisa estar numa página da lição | palavras de fora da lição |
   | Tradução igual à forma | nomes próprios |

   Depois o modelo traduz cada linha para a língua de apoio (veja o item 21), passa os significados do vocabulário para ela (a glosa do livro fica na nota) e prepara 3 perguntas de compreensão, cada uma com a resposta esperada e as linhas que a sustentam, e uma escrita curta com palavras da lição.

   A leitura é uma sessão como a investigação, gravada a cada passo. Os textos vêm com a página do livro e as faixas da lição. Tocar numa palavra mostra a glosa: a do vocabulário do livro, com a página, ou a do tutor, marcada como não conferida e guardada para as próximas consultas. Tocar no número da linha mostra a tradução. As etapas são: do que o texto trata, as perguntas (a pista aponta as linhas a reler) e a escrita, cada uma com o retorno do tutor. O balanço tem o mesmo formato do da investigação, com as glosas consultadas como uma origem possível do que foi apresentado. Respostas de leitura e escrita contam como "praticado com auxílio", nunca como domínio. O vocabulário da lição entra na memória como os exemplos de um tema, e a prática ganha o exercício **lembrar a forma** (do significado em português à palavra), que conta como evidência. Uma lição conta como lida quando a leitura dela é encerrada; o percurso sugere a primeira lição ainda não lida e, quando uma leitura começa, prepara a lição seguinte em segundo plano.

14. Configuração de sessão: na Home, escolha a língua (ou **Surpresa**), o modo (explorar, seguir um percurso ou tanto faz), a duração (5, 10 ou 20 minutos) e, se quiser, um tema em suas palavras. Nada é obrigatório, e as escolhas ficam lembradas no navegador. O código propõe o que fazer, sem modelo: cada proposta diz o que é, quanto tempo leva e por quê, e **Outra sugestão** percorre as alternativas. As opções vêm do que já existe:

   | Opção | De onde vem |
   | --- | --- |
   | Continuar | uma investigação ou leitura em andamento |
   | Revisar | exemplos com revisão vencida (no modo exploração só os dos temas, no progressivo só os das lições) |
   | Investigar | um tema montado e ainda não investigado |
   | Praticar | um tema, ou o vocabulário de uma lição lida, pelo estado na memória |
   | Ler, ou Preparar e ler | a próxima lição de um percurso |
   | Investigar, ou Montar e investigar | o próximo passo de um percurso a partir de um tema (veja o item 16) |
   | Investigar, ou Montar e investigar | o primeiro ponto de gramática ainda não investigado da última lição lida (veja o item 19) |
   | Começar um percurso | um livro de curso da língua, quando ainda não há percurso de curso nela |
   | Fazer um percurso a partir do tema | o tema investigado mais recente da língua, quando ainda não há percurso de tema nela |
   | Montar e investigar | um capítulo do sumário de uma gramática da língua que ainda não é tema (o tema sai do livro, não do modelo), ou o tema pedido |

   O que está em andamento vem primeiro; depois, o que avança o estado na memória. Uma opção que passa muito da duração perde prioridade, e a prática e a revisão são dimensionadas para caber (cerca de 1,5 exercício por minuto). Com um tema escrito, entram o que corresponde a ele e a opção de montar um tema novo. O que corresponde pode ser um tema já montado, uma lição de um percurso ou um ponto de lição; com o índice de busca semântica da língua, ele é achado também pelo significado, e não só pelas palavras do título (veja o item 20). Com a **Surpresa**, o tema novo vai para uma língua cujas gramáticas tratam do assunto no sumário. Se nenhuma trata, e todas as línguas têm o índice, ele vai para a língua dos livros mais próximos do pedido. Com a **Surpresa** sem tema, a ordem das línguas é sorteada e as propostas se alternam entre elas. Montar temas e preparar lições exige um modelo real; sem ele, essas opções aparecem bloqueadas. Na investigação e na leitura, a duração escolhida aparece no cabeçalho com o tempo desta sentada; passado o tempo, a sessão só avisa que dá para encerrar.

15. Fala: o mesmo Whisper local da escuta transcreve a sua voz, gravada pelo microfone no navegador, e o código compara o que ele entendeu com o esperado. A gravação vai crua ao servidor, é transcrita e descartada: só o que foi reconhecido fica no banco (o navegador guarda a gravação enquanto a tela está aberta, para você se ouvir). O modelo carrega na primeira gravação, alguns segundos, e é liberado da GPU depois de 10 minutos sem fala.
   - **Ler em voz alta**, na leitura de uma lição: cada linha ganha um botão **Ler**. Cada palavra volta marcada como reconhecida, parecida (o reconhecedor escreveu com uma ou duas letras de diferença; nada em palavras curtas) ou não reconhecida, e o alinhamento aceita uma palavra ouvida como duas (compostos, clíticos) e vice-versa. Números e pontuação não contam. A última tentativa de cada linha fica na sessão, aparece no balanço (as palavras que o reconhecedor não entendeu podem entrar nas dificuldades) e conta como prática com auxílio, nunca como domínio. Uma leitura só com linhas lidas em voz alta também tem balanço.
   - **Falar**, nos exercícios de forma (transformar, lembrar a forma, escuta): em vez de escrever, diga a forma. Vale a resposta em que a forma está entre as palavras reconhecidas, com a mesma tolerância da escuta (formas longas aceitam uma ou duas letras de diferença). Sem fala na gravação, nada conta como tentativa. A resposta dita entra na memória como a escrita, e no perfil conta para a **Fala**, não para as **Formas**.

   O reconhecimento é um indício de inteligibilidade, não uma nota de pronúncia: uma palavra não reconhecida pode ser a pronúncia, o ruído da sala ou um limite do reconhecedor (no árabe ele escreve sem vogais curtas, e a comparação também as ignora). Por isso a tela mostra sempre o que ele ouviu.

16. Percurso a partir de um tema: na página de um tema montado, **Fazer um percurso a partir deste tema** transforma a exploração em aprendizagem progressiva. O plano é uma tarefa da fila e exige um modelo real. O modelo propõe de 5 a 7 passos: o que o estudante precisa saber antes (base), o próprio tema e o que usa o tema ou depende dele (extensão). Cada passo tem título, por quê e termos de busca. Como referência do que os livros tratam, o modelo recebe os capítulos das gramáticas da língua. O código confere cada passo:
   - os termos de busca precisam achar ao menos 3 páginas de conteúdo nos livros da língua (não índice, sumário ou página curta); um passo sem páginas sai, e o motivo fica registrado;
   - um passo igual ao tema de origem ou a outro passo sai;
   - um passo que corresponde a um tema já montado na língua aponta para ele;
   - o capítulo de gramática cujo título contém o termo principal do passo fica como referência, e **abrir no livro** abre o leitor nele; as gramáticas de fato vêm antes, e os capítulos antes das subseções;
   - com menos de 3 passos conferidos, o modelo recebe o que não passou e propõe de novo, uma vez; se ainda faltar, o percurso fica com o erro e **Tentar de novo**.

   Cada passo vira um tema comum quando você chega nele: **Montar o tema** o monta na fila com os termos conferidos do passo, somados aos do plano do tema. Um passo conta como feito quando a investigação dele é encerrada, ou quando o tema já está demonstrado na memória. O percurso sugere o primeiro passo não feito, e começar a investigação de um passo monta o tema do passo seguinte em segundo plano. Os temas dos passos aparecem também em **Temas de exploração**, e a página de cada tema diz de que percurso ele é passo. **Refazer o plano** propõe os passos de novo, e os temas já montados voltam aos passos que se repetem. Excluir o percurso não apaga os temas.

   Quando a maior parte das páginas de uma língua vem de livros sem língua de explicação identificada, como os de norueguês para imigrantes, escritos em norueguês, a própria língua entra primeiro entre as línguas de explicação. Isso vale para o plano do percurso e para o plano de qualquer tema, e assim os termos de busca saem também em norueguês.

17. Pertinência dos exemplos: achar a forma na página não basta, porque as páginas que tratam de um fenômeno também mostram os vizinhos dele (o plural regular ao lado do fracto, o singular ao lado do plural). No plano do tema, o modelo diz o que é a forma de cada exemplo, a forma de base e de 1 a 3 fenômenos vizinhos cujos exemplos não entram, com os termos com que os livros os nomeiam. O código confere esse alcance:
   - um vizinho precisa ser da mesma categoria do tema, com uma palavra em comum ("plural regular" para "plural fracto"). Uma frase interrogativa não é vizinha do verbo em segunda posição, porque uma pergunta também pode ter o verbo em segunda posição;
   - um termo geral, contido num termo do tema, não separa nada e sai;
   - um termo que o modelo pôs na busca do tema e também entre os vizinhos é do vizinho e sai da busca ("broken plural" num tema de plural regular traria as páginas do plural fracto). Um termo já conferido nos livros, como os de um passo de percurso, fica;
   - um termo de uma só palavra na escrita da língua ("أفعال") é uma forma, não o nome de um fenômeno: busca páginas e nomeia o tema só nos livros que explicam na própria língua. Num livro em inglês, "أفعال" acha uma tabela de verbos, não o plural fracto.

   Uma raiz escrita com hífens ("d-n-w", "k-t-b") não é uma forma e não entra como forma relacionada de um exemplo. A forma relacionada também precisa ser a contraparte da forma, do mesmo tamanho, com uma palavra a mais ou a menos no máximo (*kitāb* → *kutub*; "Jeg spiser fisk i dag" → "I dag spiser jeg fisk"). Um pedaço da frase ("I dag spiser jeg fisk" ← "I dag"), um pronome solto ou a frase de onde a palavra saiu ("anrufen" ← "Ruf mich morgen an") não vale como par: ninguém prevê uma forma a partir disso. Sem o par, o teste da investigação pede uma verificação, e a prática não tem o exercício de transformar para esse exemplo. O par proposto fica guardado. No tema de verbo em segunda posição montado só com o Language-DB-V1, 27 dos 43 pares eram desse tipo; nos temas montados com livros, 26 de 74, todos num tema de ordem das palavras do alemão, e nenhum par de palavras do árabe ou do russo saiu.

   Depois de ler as páginas e antes de montar a investigação, o código põe de lado cada exemplo:

   | Conferência | O exemplo fica de lado quando |
   | --- | --- |
   | Marca na página | o termo logo depois da forma, na célula seguinte da tabela ou entre parênteses, nomeia um vizinho (na tabela, "maktabāt" e, ao lado, "(8) sound feminine plural"). Se a marca nomeia o tema ("kutub (broken plural)"), o exemplo fica, e as outras conferências não contam |
   | Seção da página | o termo mais próximo antes da forma nomeia um vizinho, em todas as ocorrências dela. O termo vale no plural e com uma palavra no meio ("sound masculine plural" é "sound plural"). Com um termo do tema logo antes ("broken plurals or sound plurals"), a passagem trata dos dois e o exemplo fica. Numa página sem nenhum dos termos, vale o último da página anterior |
   | Rótulo | o rótulo que o próprio modelo deu ao exemplo nomeia um vizinho ("plural regular"), ou, num exemplo sem forma relacionada, a forma de base ("singular feminino") |
   | Base | a forma, sem forma relacionada, é a forma de base de outro exemplo do tema (o singular listado como exemplo do plural) |
   | Nome | nem a página nem o fim da anterior nomeiam o tema ou um vizinho (a busca pelo significado trouxe uma tabela de verbos para o "plural fracto"). Não vale para um corpus de frases, que não nomeia fenômenos |
   | Adiante | a forma vem antes de tudo o que a página nomeia, a 600 caracteres ou mais do primeiro termo, e o fim da página anterior não nomeia nada: é o fim de outra seção (compostos escritos separados, como "Smør brød", no alto de uma página que só depois passa à ordem das palavras). Mais perto do termo, ainda é a mesma passagem ("Hun sang utrolig høyt", logo antes de "the V2 rule") |
   | Palavra só | o tema é de frases (a maior parte dos exemplos que passam nas outras conferências tem três palavras ou mais), e o exemplo é uma palavra só, como um verbo tirado de uma frase do corpus |

   O exemplo posto de lado fica oculto, com o motivo, e não entra na investigação, na prática nem na revisão. As contagens do tema (exemplos, livros, trechos da descoberta) e as páginas que o tutor consulta contam só os exemplos à vista: um livro cujos exemplos saíram todos deixa de aparecer nas fontes. Na página do tema, **Mostrar os exemplos postos de lado pela conferência** os lista, e **É do tema** devolve um deles: ele fica confirmado, e as conferências seguintes não mexem mais nele. **Buscar mais exemplos** confere de novo todos os exemplos. Num tema montado antes da conferência, **Conferir os exemplos** pede ao modelo o alcance (uma chamada) e confere tudo. Se a investigação usava um exemplo posto de lado e não há uma em andamento, ela é montada de novo. Também pela linha de comando:
   ```bash
   uv run --directory server isogloss topic check 1
   ```
   No "Plural fracto" do árabe, a conferência pôs de lado 8 dos 54 exemplos: quatro singulares de um exercício, três plurais regulares de uma seção sobre o "sound plural" e um singular dado como base de outro exemplo. Nenhum plural fracto saiu. No "Plural fracto" montado só com o Language-DB-V1, as tabelas da Wikipédia trazem a classe ao lado de cada plural, e o termo antes da forma é o da linha anterior: a seção deixava passar os plurais regulares femininos, e a marca pôs de lado os quatro, sem tirar nenhum plural fracto. No mesmo tema, a busca pelo significado trouxe uma página de verbos sem a palavra "plural", e o nome pôs de lado os nove verbos que vieram dela. Num tema novo de "plural regular e dual", saíram 12 plurais fractos, oito deles rotulados pelo modelo como "plural regular", e nenhum dual ou plural regular. No tema de verbo em segunda posição montado só com o Language-DB-V1, **Adiante** pôs de lado os oito compostos do fim de uma seção da Wikipédia, e **Palavra só**, os nove verbos tirados de frases do Tatoeba. Nos temas montados com livros, **Palavra só** pôs de lado seis palavras num tema de ordem das palavras do alemão, e **Adiante**, nenhum exemplo. Nenhum exemplo do árabe ou do russo saiu. Uma página que nomeia alguma coisa pode abrir uma seção nova antes do primeiro termo, com um título que não usa os termos; por isso, o fim da página anterior só diz a seção do exemplo numa página que não nomeia nada. A conferência não acha tudo: um plural regular solto numa lista de exercícios de plural fracto continua lá, assim como plurais fractos que o modelo chamou de regulares numa página que não diz "broken plural". Para isso continua valendo o **Remover**.

18. Escuta das lições: na leitura de uma lição, **Achar as linhas na gravação** transcreve as faixas do curso com o Whisper local da escuta (item 10) e procura nelas cada linha dos textos da lição. Não há modelo de linguagem nessa tarefa: o Whisper transcreve e o código alinha. As faixas vêm nesta ordem:
   - primeiro as ligadas à lição, pelo nome do arquivo ou pelas páginas;
   - sem ligação, as faixas perto da posição da lição no livro; achado um texto, só as faixas vizinhas da que o tinha.

   A busca para quando todos os textos foram achados, e as transcrições ficam no banco, como as da escuta. O alinhamento compara as palavras da linha com as reconhecidas, com a tolerância da fala (item 15). Ele aceita uma palavra ouvida como duas e vice-versa. Também aceita a narração em inglês e as repetições dos cursos, que dizem a linha em pedaços com pausas para o estudante repetir ("Jeg heter Håkon. … Jeg heter Håkon. … Og jeg bor…"): o trecho de uma linha cobre as repetições das palavras dela, sem entrar na linha vizinha.

   | Conferência | Fica de fora |
   | --- | --- |
   | Um texto precisa de 60% das palavras reconhecidas, ou de pelo menos 3 linhas com 80% que sejam 60% das linhas dele | o texto que não está na gravação (uma leitura nova, um exercício sem faixa) |
   | Uma linha precisa de metade das palavras; uma linha de uma palavra, da palavra exata | a linha que o reconhecedor não entendeu |
   | Um trecho de linha tem no máximo 5 s mais 4 s por palavra | o trecho que juntou pedaços espalhados |
   | Dois textos achados no mesmo trecho | o que casa pior (um exercício que repete as linhas do diálogo) |

   Cada linha achada ganha ▶, e cada texto ganha **▶ Ouvir o texto** com a faixa e o minuto. **O áudio não é deste texto** põe o trecho de lado, e a próxima busca (**Procurar de novo**) evita esse pedaço da gravação. Quando um percurso já tem o áudio de uma lição, as lições seguintes o ganham sozinhas: o áudio entra na fila logo depois da preparação da lição.

   O **Ditado** troca as linhas com gravação por um campo: ouça a linha (quantas vezes quiser) e escreva o que ouviu. A linha do livro só aparece depois da primeira tentativa, com cada palavra marcada:
   - **certa**: a mesma grafia, acentos incluídos;
   - **quase**: diferença de acento ou de uma letra;
   - **faltou ou diferente**: o resto.

   Enter confere. Uma linha certa leva à seguinte; uma errada fica selecionada para tentar de novo. A última tentativa de cada linha fica na sessão e aparece no balanço. O ditado conta como prática com auxílio, nunca como domínio, e no perfil entra na **Escuta**. Também pela linha de comando:
   ```bash
   uv run --directory server isogloss lesson-audio 4    # id do tema da lição
   ```
   Num curso de norueguês, a lição 1 ficou com 2 dos 3 textos (a leitura, 7 de 7 linhas, e o diálogo, 8 de 8). O terceiro é um exercício que repete o diálogo. Na lição 2 ficou com 1 dos 3 textos (6 de 6 linhas). A leitura e o outro diálogo dela não estão nas gravações do curso. Nenhuma linha foi posta num trecho errado.

19. Pontos da lição: ao preparar uma lição, o modelo também lista as seções em que ela explica a língua: **gramática**, **uso** (expressões e situações, como agradecer) e **pronúncia**. Para cada uma, copia o título do livro e dá um nome na língua de apoio, um resumo e os exemplos, com tradução. O código confere tudo nas páginas da lição:

   | Conferência | Fica de fora |
   | --- | --- |
   | O título precisa estar numa linha da página: igual, depois de um número, no começo de uma linha com até 4 palavras a mais ou partido em duas linhas | o título inventado ou parafraseado |
   | Os exemplos precisam estar na página do título ou nas 2 seguintes | o exemplo que não está no livro (ou que o PDF grafa de outro jeito) |
   | Quando o título aparece mais de uma vez, vale o lugar com mais exemplos achados (o sumário da lição vem antes da seção) | o ponto sem nenhum exemplo achado |
   | Sem exemplos perto do título, vale a página da lição com mais exemplos, desde que sejam pelo menos 2 | |
   | Os exemplos passam pelo filtro de metalíngua dos temas | o comentário em inglês tomado por exemplo |
   | | as seções que não explicam nada (exercícios, diálogos, textos de leitura, vocabulário, "Language points") |

   Na leitura, **Pontos da lição** mostra cada ponto com o título do livro e a página (↗ abre o livro), o resumo e os exemplos; os nomes dados pelo tutor, as traduções e os resumos aparecem como do tutor. Numa lição preparada antes desta fase, **Achar os pontos da lição** faz só essa parte, na fila; **Procurar de novo** refaz, mantendo as ligações com os temas. No percurso, cada lição lista os seus pontos.

   **Investigar este ponto** transforma um ponto de gramática num tema de exploração: o tema é montado a partir dos livros, com o título da seção como termo de busca, e a lição continua apontando para ele. Se já existe um tema sobre o ponto, a conferência liga os dois, sem montar outro. O tema é achado pelo nome, pelo termo do livro ou pelo significado (veja o item 20). Um tema montado depois da conferência é procurado de novo quando você pede para investigar o ponto. A página do tema diz de que lição ele veio ("Ponto da Lição 1, do percurso …"), e a Home sugere investigar o primeiro ponto de gramática ainda não investigado da última lição lida. Também pela linha de comando:
   ```bash
   uv run --directory server isogloss lesson-points 4    # id do tema da lição
   ```
   No mesmo curso, a lição 1 ficou com 6 pontos (4 de gramática e 2 de uso) dos 8 propostos, e a lição 2 com 7. Nas tentativas, ficaram de fora, por exemplo, "hun er" (o PDF tem "him er") e um comentário em inglês tomado por exemplo. Na lição 2, o título "How to negate simple sentences" só está no sumário da lição; o ponto ficou na página em que estão os exemplos de negação.

20. Busca semântica: um índice de vetores das páginas, calculado pelo Ollama local com o bge-m3 (multilíngue), acha as páginas pelo significado, inclusive com a pergunta em outra língua ("modo jussivo" acha as páginas sobre o *jussive* nas gramáticas em inglês). O índice fica em `data/vectors.sqlite`, separado do banco; apagar o arquivo desfaz tudo. A conferência dos exemplos continua exata, sobre o texto: a busca só escolhe as páginas que o modelo lê.
   - **Montagem dos temas:** cada termo de busca do modelo entra na busca exata e na semântica, e o pedido do estudante, como ele escreveu, entra na semântica. A semântica pesa metade: o termo achado no livro continua na frente, e a semântica completa a lista e acha o que a frase exata não acha. O resultado da tarefa conta por qual busca as páginas vieram (`via`: exata, semântica ou as duas).
   - **Perguntar aos livros:** a pergunta também procura, pelo significado, as páginas dos livros do tema.
   - **O tema escrito na Home:** dois textos tratam do mesmo assunto quando a busca semântica de um cai nas páginas do outro. A semelhança entre as frases sozinha não basta: "pronomes possessivos" fica mais perto de "pronomes pessoais" do que muitos sinônimos.
     - Um tema já montado é proposto quando a busca pelo pedido cai em alguma página dos exemplos dele e as frases são parecidas. Assim, "plurais irregulares" propõe o tema "Plural fracto", sem palavra em comum. As páginas sozinhas não bastam numa biblioteca pequena: no russo, "modo jussivo" cai por acaso em páginas do tema "Aspecto verbal".
     - Um ponto de lição é proposto quando a busca cai nas páginas da lição; entre os pontos dela, vale o mais parecido com o pedido. Assim, "verbo ser" propõe o ponto "Presente do verbo 'ser'" da Lição 1.
     - Um tema achado só por uma palavra do título sai quando os livros tratam do pedido em outras páginas: "plural sadio" não propõe mais o tema "Plural fracto".
     - Com a **Surpresa**, a língua do tema novo é a dos livros mais próximos do pedido, se todas as línguas têm o índice.
   - **Pontos de lição:** um ponto de gramática é ligado a um tema existente quando as duas coisas valem: a busca pelo título do ponto cai em duas ou mais páginas dos exemplos do tema, e as frases são parecidas. A ligação é feita na conferência dos pontos, e de novo quando você pede para investigar o ponto.
   - **O índice de uma língua** entra sozinho na fila (tarefa "o índice de busca semântica de uma língua") quando um tema da língua começa a ser montado e faltam páginas no índice. Esse tema usa o que já houver; os seguintes, o índice completo. Só páginas novas ou que mudaram (extração, OCR) são calculadas de novo. Norueguês e árabe levam cerca de 10 minutos numa RTX 4070; alemão e russo, cerca de 7.
   - Sem o modelo no Ollama, com `ATLAS_EMBED_MODEL` vazio ou com o Ollama fora do ar, tudo volta à busca exata, sem erro.

   Medido em 34 fenômenos do norueguês e do árabe, pedidos em português: com a busca híbrida, todos os pedidos acham alguma página da seção certa das gramáticas, contra 28 de 34 só com a exata. Os números estão em [experiments/busca-semantica.md](experiments/busca-semantica.md).
   ```bash
   ollama pull bge-m3
   uv run --directory server isogloss vectors index nor ara                     # ou deixe a fila fazer
   uv run --directory server isogloss vectors search ara "plural fracto"        # --mode exact | semantic | hybrid
   uv run --directory server isogloss vectors eval nor ara --out relatorio.json
   ```

21. Três línguas: a interface sai em inglês, português ou espanhol (inglês por padrão; quem já usava o Isogloss continua em português). A escolha (**Língua da interface**, em **Configurações**) fica guardada no servidor e vale também para as mensagens dele: erros, nomes das tarefas da fila e os porquês das propostas da Home. Plurais, números e datas seguem a língua (`Intl`).
   - **A língua de apoio** (**Língua do tutor**, em **Configurações**) é a língua em que o tutor explica, pergunta e traduz: as traduções das linhas, os significados do vocabulário, as glosas, os nomes e os resumos dos temas, dos pontos de lição e dos percursos de tema, os enunciados e os balanços. Sem escolha própria, é a da interface. Os prompts continuam escritos em português e recebem a língua de apoio como parâmetro.
   - **O que já foi feito** fica guardado na língua em que foi feito. Trocar a língua de apoio põe na fila a tarefa "a tradução para a língua de apoio", que traduz o que falta com o modelo, em lotes, e guarda a tradução ao lado do original: voltar à língua anterior não custa nada, e nada é perdido. Até a tarefa terminar (ou sem modelo real), aparece o original. Montar um tema de novo, ou planejar de novo um percurso de tema, o faz na língua de apoio atual.
   - **Fica como está:** o que vem dos livros (títulos, cabeçalhos, os textos e as formas da língua estudada), as suas respostas e as falas do tutor numa investigação em andamento. Os nomes das lições ("Lição 3 · …") e os enunciados da leitura são do Isogloss e aparecem na língua da interface.
   - Para conferir a interface, `npm run i18n` (em `atlas-linguistico-pessoal`) aponta frases fora dos catálogos e catálogos incompletos; os testes do servidor fazem o mesmo com os catálogos dele (`server/atlas/locales`).

22. Language-DB-V1: uma coleção pública, montada só com fontes abertas, ao lado da biblioteca pessoal (`server/atlas/ldb`). Nada dela vem da biblioteca pessoal: é o conteúdo que pode aparecer no produto público, em demos e em capturas de tela.
   - **As fontes**, cada uma com a licença conferida: 12 artigos de gramática da Wikipédia em inglês, cada um numa revisão fixa (CC BY-SA 4.0), que fazem o papel das explicações; as frases do Tatoeba em norueguês bokmål e árabe, com a tradução em inglês, português e espanhol quando há (CC BY 2.0 FR); e as frases analisadas do Universal Dependencies r2.19: o norueguês bokmål NDT (CC BY-SA 4.0) e o árabe PUD (CC BY-SA 3.0), que tem as mesmas mil frases em inglês, português e espanhol. Ficam de fora, por ora: o PADT árabe (CC BY-NC-SA, não comercial), o Common Voice (o download exige aceitar termos com uma conta), o Wiktionary, o Språkbanken e as gramáticas em domínio público.
   - **Reproduzível:** `isogloss ldb fetch` baixa os arquivos (uns 70 MB) para `data/ldb/raw`, fora do git, e confere cada um com a soma SHA-256 fixada em `server/atlas/ldb/lock.json`, que é versionado. Um arquivo que mudou na fonte (o Tatoeba refaz os exports toda semana) é recusado até ser conferido e fixado de novo com `--repin`. `isogloss ldb build` monta as fontes no banco em segundos; `isogloss ldb status` resume.
     ```bash
     uv run --directory server isogloss ldb fetch      # ou só algumas: isogloss ldb fetch wikipedia tatoeba
     uv run --directory server isogloss ldb build
     uv run --directory server isogloss ldb status
     ```
   - **No banco:** cada documento vira um material da coleção Language-DB-V1 (`origin = 'ldb'`; a varredura da biblioteca não o toca), com páginas como as dos livros, de até ~2500 caracteres (nos artigos, uma página nova a cada seção), e os **itens**: cada frase, ou cada página de artigo, com a fonte, o número, o autor, a licença e o endereço.
   - **Nos temas:** as explicações são achadas nos artigos (e nos livros, se houver) pelos termos de busca do tema, como sempre; depois, uma rodada de uso busca as formas achadas nas frases do Tatoeba e dos treebanks (até 3 páginas), que trazem os exemplos em frases inteiras, com tradução. A conferência é a mesma dos livros: a forma tem de estar no texto da página. Cada exemplo guarda o item em que foi achado e o cita, por exemplo "Language-DB-V1 · Tatoeba nº 12345 · autor · CC BY 2.0 FR", com link para a frase. As frases não entram no índice de busca semântica (são achadas pela forma exata) nem contam como língua das explicações; os artigos entram nos dois.
   - **Na interface:** o leitor abre as páginas da coleção (sem página original nem OCR) com os créditos de cada item, e a **Biblioteca** tem, ao lado dos livros, o cartão **Language-DB-V1**, com a versão, a licença e a atribuição de cada fonte.
   - **Só com a coleção pública**, para demos e capturas de tela: um banco à parte, sem a biblioteca pessoal. Crie `data/ldb-demo/demo.env` com `ATLAS_DB_PATH=data/ldb-demo/atlas.db` e `ATLAS_LIBRARY_ROOT` apontando para uma pasta vazia, monte a coleção nele e suba a API com esse arquivo (é o que faz a configuração `atlas-api-demo` de `.claude/launch.json`):
     ```bash
     uv run --directory server --env-file ../data/ldb-demo/demo.env isogloss ldb build
     uv run --directory server --env-file ../data/ldb-demo/demo.env isogloss serve
     ```

23. Interface (Marginalia): a direção escolhida no Claude Design ("sala de leitura" com a legenda de um levantamento linguístico), em claro e escuro, no celular e no computador. As regras que valem em todas as telas:
   - **Três vozes, três tipos:** a língua estudada sai sempre em serifa (Noto Serif; o árabe em Noto Naskh Arabic, maior e da direita para a esquerda); a interface e o tutor, em Inter; as referências (livro, página, item, licença), em IBM Plex Mono.
   - **Quem disse o quê:** o que o tutor propôs (glosas, traduções, notas, resumos, balanços) vem em violeta, com o losango vazado ◇ (não verificado); o que veio da fonte e o código conferiu leva o quadrado cheio ■; o que você escreveu, em azul. As glosas seguem Leipzig, com os rótulos gramaticais (PL, PST, 1SG) em versalete.
   - **As fontes:** cada exemplo tem o chip da página (o cadeado é um livro seu, que fica nesta máquina; o cilindro, a coleção aberta, com a licença), que abre o leitor na página.
   - **As evidências:** cinco estados com o mesmo desenho em todas as telas (não encontrado, apresentado, com ajuda, demonstrado, lembrado depois de um intervalo). Na leitura e nos ditados, as palavras levam marcas (quase, faltou, a mais, parecido, não reconhecido), e a certa fica sem marca.
   - **Sem pontos nem níveis:** um só acento (verde-azulado), sem sombras. O encerramento é um registro, não uma nota, e cada item tem **Corrigir o tutor**.
   - **Tema:** segue o do sistema; **Tema visual**, em **Configurações**, fixa claro ou escuro (guardado no navegador).
   - As telas: Hoje (a frase "Tenho 10 min para … e quero …", a sugestão e o porquê, ao lado: lembrar, percursos, suas línguas), tema (resumo do tutor, exemplos verificados, postos de lado pela conferência; ao lado: suas evidências e as fontes), investigação (dados à esquerda, seu caderno à direita), leitura (linhas numeradas, glosa na margem, modos ler, ditado e em voz alta; J/K passam de linha), Memória (tabela de evidências por item, com as datas ligadas às sessões), Mapa (veja o item 24), percursos (a rota com os pontos: feito, aqui, adiante), Biblioteca (seus livros e, ao lado, a coleção aberta) e encerramento.
   - **Outras escritas:** o texto da língua leva a etiqueta BCP 47 certa (`lang="ar"`, não `ara`; `langTag()` em `src/components/ui.js`), que escolhe a fonte da escrita e a voz do leitor de tela. As serifas do japonês, chinês, coreano e devanágari só são baixadas quando um texto dessas línguas aparece.
   - Os tokens (cores, tipos, raios) estão em `atlas-linguistico-pessoal/src/styles/tokens.css`, com os nomes do kit do Claude Design (`--font-ui`, `--font-tl`, `--font-ref`, `--r-mark` … `--r-card`) como apelidos, e os ícones e o seletor de tema em `src/components/ui.js`.

24. Mapa de conhecimento (**Mapa**, na navegação): o território explorado em cada língua e o que está perto, como um atlas, sem gamificação. Os nós são os temas de exploração (círculo), as lições dos livros de curso seguidos e os pontos delas (quadrado) e as competências do perfil (pílula). As ligações são só as que o código já conhece: os passos de um percurso de tema, em ordem (base → tema → extensão), a ordem das lições de um livro e os pontos de cada lição. O ponto que virou tema é o próprio tema, e um tema que está em mais de um lugar aparece uma vez, no primeiro grupo que o alcança (os percursos de tema, depois os livros, depois os temas soltos); as ligações dos outros grupos chegam a ele de lá.
   - **O estado de cada nó vem da memória** (item 7), com o mesmo desenho em todas as telas. "Perto" é o que ainda não foi visto: um passo de percurso ou uma lição ainda não montados (de um livro aparecem as lições preparadas, as anteriores e a seguinte; as outras ficam contadas), um ponto de uma lição ainda não lida, uma competência sem respostas. A competência segue a regra dos temas sobre as respostas de todos os temas da língua: 3 exemplos acertados de primeira, sem pista (demonstrada), ou de primeira depois de um intervalo (recuperada); as respostas abertas (hipóteses, leitura, escrita, linhas lidas ou ditadas) mostram só prática com auxílio.
   - **Nada bloqueia e nada pontua:** todo nó abre, e o painel mostra as evidências (as datas das sessões que sustentam cada estado, ligadas a elas), em que o nó se apoia, aonde leva, o que está perto, e o caminho: abrir o tema, a lição ou o percurso, ou o perfil da língua.
   - **Com centenas de nós:** foco numa língua ou num percurso, busca pelo nome ou por uma forma, aproximar e afastar (Ctrl com a roda, os botões ou + e −; de longe, só os marcadores e os nomes dos grupos), enquadrar tudo (0), o minimapa e as setas do teclado para passar de um nó ao vizinho. No celular, a vista padrão é a **Lista**, com o mesmo painel em cada linha. O desenho é calculado no navegador (`src/views/map.js`) a partir de `GET /api/map` (`server/atlas/learn/knowledge_map.py`).

Páginas sem texto, ou com a escrita da língua ilegível no PDF, podem ser transcritas pelo modelo de visão local (`ATLAS_OCR_MODEL`, padrão `qwen2.5vl:7b` no Ollama), no leitor ou em lote:
```bash
uv run --directory server isogloss ocr 30 --pages 140-160
```

Testes do servidor:
```bash
uv run --directory server pytest
```

## Tarefas em segundo plano

Varredura, extração, montagem do Language-DB-V1, montagem de tema, preparação de lição, pontos de uma lição, índice de busca semântica, plano de percurso, conferência de um tema, escuta, áudio de uma lição, balanço e tradução para a língua de apoio rodam numa fila gravada no banco (tabela `jobs`), em duas raias que andam em paralelo: **biblioteca** (varredura, extração e Language-DB-V1) e **modelo** (tema, lição, pontos da lição, índice semântico, percurso, conferência, escuta, áudio de lição, balanço e tradução, que disputam a GPU). Em cada raia roda uma tarefa por vez; as outras esperam e a interface mostra "na fila, depois de …". Qualquer tarefa pode ser cancelada (na fila, sai na hora; rodando, para no próximo passo). Se o servidor for reiniciado no meio, a tarefa que rodava fica "interrompida" (o tema, a lição ou o percurso volta ao que tinha), exceto o balanço, que volta para a fila e é refeito. `GET /api/jobs` lista as tarefas em andamento.

## Endereços da interface

Cada tela tem endereço próprio, então recarregar, voltar e abrir em outra aba funcionam: `#/` (Home), `#/biblioteca`, `#/memoria`, `#/mapa`, `#/revisar`, `#/tema/N`, `#/tema/N/praticar`, `#/investigacao/ID`, `#/balanco/ID`, `#/lingua/CÓDIGO`, `#/percursos`, `#/percurso/N`, `#/leitura/ID`, `#/boas-vindas?passo=N` (o assistente da primeira vez). A prática e a revisão aceitam o tamanho e os filtros que a configuração da sessão escolheu: `#/tema/N/praticar?n=15`, `#/revisar?n=8&lingua=ara&tipo=temas` (ou `tipo=licoes`).

## Estados dos materiais

| Estado | Significado |
| --- | --- |
| Texto extraível | PDF/EPUB com camada de texto — pronto para extração |
| Precisa de OCR | PDF escaneado (ou majoritariamente) |
| Requer conversor | DjVu, DOC, CHM, RAR… |
| Mídia disponível | Áudio/vídeo/imagens completos |
| Baixando | Arquivo ainda com trechos zerados (download parcial) |

Para corrigir a classificação de uma coleção, acrescente uma regra em `data/rules.toml` (o modelo, com a explicação de cada campo, é `server/atlas/catalog/rules.example.toml`; outro arquivo em `ATLAS_RULES_FILE`) e rode `isogloss scan` de novo (as identidades dos materiais são estáveis entre varreduras). O arquivo é desta máquina e fica fora do git, porque descreve as pastas da sua biblioteca.

## Tutor de IA

O provedor é escolhido no assistente da primeira vez ou em **Configurações**; as chaves e endereços ficam apenas em `server/.env` (o assistente grava as chaves lá):

- **Mock**: respostas simuladas, sem rede.
- **Anthropic Claude**: `claude-opus-5-5` por padrão, com fallback de servidor ativado; extrai exemplos com saída estruturada.
- **Ollama (local, API nativa)**: `ATLAS_OLLAMA_MODEL` (padrão `qwen3.5:9b-q4_K_M`) com contexto de `ATLAS_OLLAMA_NUM_CTX` tokens. Use este, e não o OpenAI-compatível, para o Ollama: a rota compatível fica presa a 4096 tokens, curta para páginas inteiras.
- **OpenAI-compatível**: LM Studio, OpenRouter (e Ollama, com contexto curto). Com modelos locais de raciocínio (ex.: qwen3.5), veja `ATLAS_OPENAI_REASONING_EFFORT` no `.env.example`.
- **Google Gemini**: requer `GEMINI_API_KEY`.
