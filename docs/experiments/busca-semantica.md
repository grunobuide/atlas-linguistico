# Busca semântica: primeira medição (Fase 17, antecipada)

25 de novembro de 2026. O código está em `server/atlas/content/vectors.py` (índice e buscas) e em `server/atlas/content/vector_eval.py` (medição). Pela linha de comando: `isogloss vectors index | search | stats | eval`.

## O que foi montado

- **Modelo:** bge-m3 (multilíngue, 568M parâmetros, 1024 dimensões), pelo Ollama local (`/api/embed`).
- **Índice:** as páginas com texto dos livros de norueguês e de árabe, partidas em trechos de até 1.200 caracteres nas quebras de linha; a página vale o melhor trecho. Fica num arquivo à parte (`data/vectors.sqlite`, 193 MB), fora do banco principal.
- **Buscas comparadas:**
  - **exata:** a de hoje na montagem dos temas, a frase no índice FTS, por bm25;
  - **semântica:** o cosseno com os trechos, em numpy;
  - **híbrida:** a fusão das duas por posição (RRF, k = 60).

| Língua | Páginas | Trechos | Tempo de indexação (RTX 4070) |
| --- | --- | --- | --- |
| Norueguês | 5.124 | 9.877 | 2,5 min |
| Árabe | 14.741 | 31.642 | 7,7 min |

Uma pergunta leva cerca de 70 ms na busca semântica (vetor da pergunta mais o produto com 31 mil trechos) e 10 a 20 ms na exata.

## Como foi medido

Sem modelo de linguagem e sem marcação manual, com o que o banco já sabe:

- **Conceitos:** 15 fenômenos do norueguês e 19 do árabe, pedidos em português ("plural fracto", "modo jussivo") e com o termo dos livros em inglês ("broken plural", "jussive mood"). As páginas certas são as das seções das gramáticas cujo título nomeia o fenômeno, com até 12 páginas por seção.
- **Pontos de lição:** os 6 pontos conferidos da Lição 1 do curso de norueguês, pelo nome em português e pelo título do livro; a página certa é a da seção na lição e as 2 seguintes.
- **Temas:** o tema "Plural fracto"; as páginas certas são as dos exemplos conferidos.

Contam só as páginas que a montagem de um tema aceita: nem curtas, nem índice ou sumário. As medidas:
- **acerto@10:** alguma página certa entre as 10 primeiras;
- **P@10:** a fração das 10 que são certas;
- **MRR:** 1 / a posição da primeira página certa.

As páginas certas são poucas, sobretudo no norueguês (de 1 a 7 por conceito, quase sempre num livro só). Por isso a P@10 é baixa para todas as buscas, e uma página boa de outro livro conta como errada. A medida que melhor compara as buscas é o acerto@10.

## Resultados

| Conjunto | Pergunta | Busca | acerto@10 | P@10 | MRR | Sem resultado |
| --- | --- | --- | --- | --- | --- | --- |
| Conceitos, árabe (19) | português | exata | 0,10 | 0,06 | 0,08 | 17 |
| | | semântica | **0,95** | 0,35 | 0,55 | 0 |
| | | híbrida | **0,95** | 0,36 | 0,58 | 0 |
| | inglês | exata | 0,79 | 0,36 | 0,60 | 1 |
| | | semântica | **1,00** | 0,40 | 0,64 | 0 |
| | | híbrida | 0,95 | **0,42** | **0,69** | 0 |
| Conceitos, norueguês (15) | português | exata | 0,00 | 0,00 | 0,00 | 4 |
| | | semântica | 0,60 | 0,07 | 0,23 | 0 |
| | inglês | exata | 0,87 | 0,15 | 0,74 | 2 |
| | | semântica | 0,87 | 0,12 | 0,41 | 0 |
| | | híbrida | **1,00** | **0,19** | **0,86** | 0 |
| Pontos da lição, norueguês (6) | português | exata | 0,00 | 0,00 | 0,00 | 6 |
| | | semântica | 0,50 | 0,05 | 0,26 | 0 |
| | título do livro | exata | 0,83 | 0,12 | 0,83 | 1 |
| | | híbrida | **1,00** | **0,17** | **0,92** | 0 |
| Tema "Plural fracto" | português | exata | 0 | 0 | 0 | 1 |
| | | semântica | 1 | 0,20 | 0,33 | 0 |

## O que isso diz

1. **Perguntar em português funciona sem o modelo, no árabe.** A pergunta em português cai no capítulo certo em 18 de 19 conceitos, com a mesma precisão da busca exata pelo termo em inglês. Exemplos: "modo jussivo", "letras solares e lunares", "inna e suas irmãs", "diptotos". Hoje é o modelo que traduz o pedido da Home em termos de busca. A busca semântica pode achar as páginas antes dele, ou sem ele.
2. **No norueguês, a pergunta em português ainda é fraca** (acerto em 60%, e a primeira página certa costuma vir longe do topo: MRR 0,23). Os livros de norueguês têm muitas páginas escritas em norueguês e poucas seções de gramática em inglês, e a medição só conta essas seções. Uma página boa em norueguês ("Modale verb", numa gramática norueguesa) conta como errada.
3. **A híbrida é a melhor com o termo em inglês:** acerto em 100% no norueguês, contra 87% da exata, e a melhor MRR nas duas línguas. A semântica cobre o que a frase exata não acha: "passive voice" e "future tense" não aparecem com essas palavras nos livros de norueguês, e o título de uma seção de diálogo está quebrado em linhas no PDF. A exata, por sua vez, põe primeiro a página que tem o termo.
4. **Os pontos de lição se ligam bem pelo título do livro:** a híbrida acha a seção da lição em 6 de 6, quase sempre em 1º lugar (MRR 0,92). Pelo nome em português, só em metade.
5. **Custo:** 10 minutos de GPU para indexar as duas línguas, 193 MB em disco, 70 ms por pergunta. A conferência dos exemplos continua exata, sobre o texto.

## Recomendação para a Fase 17

- Usar a **híbrida** na montagem dos temas: os termos do modelo, como hoje, mais o pedido do estudante como veio, em português. Também em **Perguntar aos livros**, e para ligar os pontos de lição a temas existentes. *(Feito nos temas e em Perguntar aos livros; veja abaixo.)*
- Manter a exata para formas (palavras da língua estudada), onde ela é precisa e a semântica não acrescenta.
- Indexar as outras línguas sob demanda, quando a primeira montagem de tema da língua pedir. *(Feito.)*
- Medir de novo com páginas certas melhores no norueguês (seções das gramáticas escritas em norueguês) antes de confiar na pergunta em português nessa língua.
- Não foi comparado: o nomic-embed-text (só inglês). A indexação dele disputou o Ollama com a medição e foi interrompida.

## Integração na montagem dos temas

Na montagem de um tema, cada termo do modelo entra na busca exata e na semântica, e o pedido do estudante (em português) entra na semântica. Na fusão, a semântica pesa metade da exata. Com pesos 1, 0,5 e 0,3 o total quase não mudou; com 0,5, quando a exata acha o termo do livro, a página dela continua na frente.

A medição simulou a escolha das 10 páginas que o modelo leria, para os mesmos 34 conceitos: o pedido em português e um termo em inglês, como o que o modelo propõe. Nenhum tema foi montado, e nada foi gravado no banco.

| | Norueguês, exata | Norueguês, híbrida | Árabe, exata | Árabe, híbrida |
| --- | --- | --- | --- | --- |
| Conceitos com alguma página certa | 13 de 15 | **15 de 15** | 15 de 19 | **19 de 19** |
| Páginas certas / páginas lidas | 23 / 78 | 24 / 150 | 69 / 171 | 71 / 190 |
| Livros com página certa (média) | 0,9 | 1,1 | 1,4 | 1,8 |
| Tempo da escolha | ~10 ms | ~150 ms | ~15 ms | ~170 ms |

- **O ganho:** nenhum pedido fica sem página certa.
  - Sem a híbrida, a busca exata não achava nada em "voz passiva" e "futuro" (norueguês) e em "inna e suas irmãs" (árabe).
  - Em "voz passiva" e "adjetivo de relação" (árabe), a exata só achava páginas erradas.
  - As páginas certas também vêm de mais livros.
- **O custo:**
  - No norueguês, a exata muitas vezes acha menos de 10 páginas, e a híbrida completa as 10. O modelo lê quase o dobro de páginas, e a montagem fica mais longa.
  - Em alguns conceitos, a semântica tira do lugar páginas certas da exata (em "diptotos", de 6 para 3). Pela medição, que só conta as seções com o nome do fenômeno no título, essas páginas trocadas contam como erradas, mesmo quando tratam do assunto.
- A primeira escolha depois de o servidor subir leva alguns segundos, porque carrega o modelo e a matriz da língua.

Em **Perguntar aos livros**, a pergunta "por que alguns plurais mudam as vogais de dentro da palavra?", no tema "Plural fracto", passa a trazer primeiro a abertura do capítulo de uma gramática sobre os plurais fractos. Sem a semântica, ela vinha em segundo, depois de uma página de revisão com a lista dos padrões.

## Do que trata um pedido: a Home e os pontos de lição

O código está em `server/atlas/learn/meaning.py`. Duas perguntas, sem modelo de linguagem:
- O pedido escrito na Home trata de um tema que já existe, ou de um ponto de uma lição?
- Um ponto de lição trata de um tema que já existe?

### A semelhança entre frases não basta

Primeiro foi medido o cosseno entre frases curtas: os nomes dos 34 conceitos, em português e em inglês, e 37 pares escritos à mão (pedidos como na Home contra títulos de temas). Os sinônimos e os fenômenos vizinhos se misturam:

| Pares | Cosseno |
| --- | --- |
| Mesmo conceito, português e inglês | de 0,51 ("estado construto", "idafa construct") a 0,92 |
| Conceitos diferentes, português e inglês | até 0,79 ("pronomes possessivos", "personal pronouns") |
| Conceitos diferentes, em português | até 0,80 ("pronomes possessivos", "pronomes reflexivos") |
| Pedido e tema sobre a mesma coisa | de 0,45 ("V2", "Verbo em Segunda Posição") a 0,95 |
| Pedido e tema vizinho | até 0,76 ("voz passiva", "Voz ativa") |

Nenhum limite separa os dois grupos. Os pontos reais da Lição 1 de norueguês, comparados com os temas existentes (todos de outros fenômenos), chegam a 0,64.

### As páginas separam

Com as páginas, o critério é outro: as 20 páginas úteis mais próximas do pedido caem nas páginas dos exemplos do tema? O tema real "Plural fracto" tem exemplos em 9 páginas.

| Pedido | Páginas do tema entre as 20 do pedido |
| --- | --- |
| broken plurals | 7 |
| plural quebrado | 5 |
| padrões do plural | 4 |
| plural fracto | 3 |
| plurais irregulares | 1 |
| dual, plural sadio, diptotos, estado construto, adjetivo de relação, modo jussivo, verbos fracos, números cardinais, artigo definido, pronomes sufixos | 0 |

Com as seções das gramáticas no lugar dos exemplos de um tema, a separação piora. São seções de até 12 páginas, e as vizinhas dividem páginas. Assim, o conceito certo fica no topo em 33 de 43 pedidos no árabe e em 11 de 31 no norueguês. Os exemplos de um tema são páginas mais precisas que uma seção inteira.

Nos pontos de lição, as seções de uma lição dividem as mesmas páginas: os 4 pontos de gramática da Lição 1 estão nas páginas 14 a 18. A página acha a lição, e a semelhança das frases escolhe o ponto:

| Resultado | Pedidos |
| --- | --- |
| O ponto certo | "verbo ser", "o verbo være" e "tempo presente" (o presente), "profissões" e "pronomes pessoais" |
| Nenhum ponto | "pretérito", "plural dos substantivos", "artigo definido", "verbos modais", "negação", "números", "ordem das palavras" e "adjetivos" |

"agradecer" e "obrigado" também não acham ponto: "Dizer obrigado" é um ponto de uso, que não vira tema.

### As regras adotadas

- **Tema na Home:** pelo menos 1 página dos exemplos do tema entre as 20 do pedido, e cosseno ≥ 0,6. "plurais irregulares" acha "Plural fracto" assim: 1 página, cosseno 0,65 com o termo "plural patterns". A página acha, e a frase confirma, porque as páginas sozinhas não bastam numa biblioteca pequena. No russo (1.387 páginas), "modo jussivo" caía em 2 páginas do tema "Aspecto verbal", com cosseno 0,51.
- **Tema achado só pelas palavras:** sai quando nenhuma página dos exemplos está entre as do pedido e o cosseno é menor que 0,7. "plural sadio" tinha uma palavra em comum com "Plural fracto" e propunha esse tema; agora não propõe.
- **Ponto na Home:** uma página da lição entre as do pedido; entre os pontos dela, o de maior cosseno, se for ≥ 0,6.
- **Ponto ligado a um tema sem perguntar:** as duas coisas juntas, 2 páginas e cosseno ≥ 0,6.

A escolha da língua de um tema novo, na Surpresa, usa a nota da página mais próxima do pedido em cada língua. Com os pedidos em português dos 34 conceitos, ela acertou a língua de origem em 25. No árabe foram 18 de 19; o erro foi "orações relativas", que também existe no norueguês. No norueguês foram 7 de 15: artigo definido, imperativo, voz passiva e os outros erros existem também nas gramáticas de árabe. A escolha só vale quando todas as línguas prontas têm o índice; se não, a língua continua sorteada.

Para isso foram indexadas também as outras duas línguas prontas da biblioteca:

| Língua | Páginas | Trechos | Tempo |
| --- | --- | --- | --- |
| Alemão | 10.434 | 23.263 | cerca de 6 minutos |
| Russo | 1.387 | 2.530 | 38 s |

O arquivo dos vetores passou a ter 313 MB. Com as quatro línguas, 14 pedidos na Surpresa:
- **Língua escolhida, sem tema que já trate do pedido:**
  - "modo jussivo", "diptotos", "letras solares e lunares", "hamza" e "dual" vão para o árabe;
  - "verbos de movimento" vai para o russo;
  - "verbos separáveis", "casos gramaticais" e "gênero neutro" vão para o alemão;
  - "verbos modais" vai para o norueguês.
- **Proposto o tema que já existe:** "ordem das palavras" ("Verbo em Segunda Posição", alemão), "aspecto perfectivo" ("Aspecto verbal", russo) e "plural fracto".
- **O erro:** "artigo definido pós-posto" foi para o árabe, e não para o norueguês.

Uma proposta da Home com um tema escrito leva de 70 a 340 ms numa língua só e de 320 a 450 ms na Surpresa, com o índice das quatro línguas. Os títulos já calculados ficam guardados no arquivo dos vetores.
