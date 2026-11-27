# Atlas Linguístico Pessoal

Aplicativo web de aprendizagem autodirigida de línguas para uso pessoal, combinando exploração linguística livre, percursos progressivos e memória pedagógica baseada em evidências.

Esta pasta é o frontend. Catálogo da biblioteca e tutor de IA ficam no servidor Python em `../server` — veja o [README da raiz](../README.md) e o [guia em português](../docs/guia.md).

## Estrutura do projeto

```text
├── index.html                  # Entrada da aplicação
├── package.json                # Vite / ES Modules
├── vite.config.js              # Proxy de /api para a API em 127.0.0.1:8000
└── src/
    ├── main.js                 # Rotas na URL (#/tema/3, #/investigacao/…, #/percurso/1, #/leitura/…, #/revisar?n=8), Home e inicialização
    ├── styles/
    │   └── tokens.css          # Tokens visuais (cores, fontes, espaçamento) — edite aqui para customizar o tema
    ├── api/
    │   └── client.js           # Cliente HTTP da API (detecta servidor offline)
    ├── ai/
    │   └── provider.js         # Lê e salva a escolha do provedor de IA (as chaves ficam no servidor)
    ├── views/
    │   ├── library.js          # Biblioteca: catálogo real, filtros, busca nos livros e varredura
    │   ├── reader.js           # Leitor de páginas (texto ao lado da página original, OCR local, faixas de áudio)
    │   ├── start.js            # Configuração de sessão na Home: língua ou surpresa, modo, duração e tema opcional; a proposta do servidor (inclusive investigar um ponto de lição) e o preparo de línguas
    │   ├── topics.js           # Temas: a lista na Home; página do tema (ou do vocabulário de uma lição) com exemplos, estado, perguntas aos livros, preparo da escuta, os percursos de que o tema faz parte, a lição de onde veio (quando é um ponto de lição) e a conferência da pertinência (exemplos postos de lado, com o motivo, e "É do tema")
    │   ├── paths.js            # Percursos: escolher um livro de curso (lições com preparar, ler, praticar, vocabulário e os pontos de cada lição) ou seguir os passos de um percurso a partir de um tema (montar, investigar, abrir o capítulo no livro)
    │   ├── practice.js         # Prática de um tema e revisão espaçada: um exercício por vez (inclusive escuta e lembrar a forma), com livro e página; as formas também podem ser ditas em voz alta
    │   ├── session.js          # Sessões gravadas no servidor a cada passo: investigação socrática (etapas, pistas, retornos do tutor) e leitura de lição (glosas, tradução por linha, faixas, trecho da gravação por linha, ditado, leitura em voz alta, pontos da lição com "Investigar este ponto", perguntas, escrita)
    │   ├── memory.js           # Mapa de aprendizagem: estado de cada tema e as sessões que o sustentam
    │   ├── closing.js          # Encerramento de uma sessão: balanço do tutor, linhas lidas em voz alta, correções e próximo passo (inclusive a próxima lição)
    │   ├── welcome.js          # Assistente da primeira vez (#/boas-vindas?passo=N): interface, línguas para estudar, tutor (Ollama ou chave, com teste), seus livros e o Language-DB-V1
    │   └── language.js         # Perfil da língua: objetivos, o que retomar, percursos, temas, competências, sessões e livros
    ├── state/
    │   └── store.js            # Estado da navegação (tela, tema, sessão, língua)
    └── components/
        ├── LinguisticDatum.js  # Dado linguístico: forma, transliteração, glosa Leipzig, tradução e fonte (RTL)
        ├── AudioPlayer.js      # Player de áudio no rodapé (continua tocando entre telas), botões das faixas e trechos dos exemplos
        └── Recorder.js         # Fala: grava pelo microfone (MediaRecorder), envia ao reconhecedor do servidor e mostra o que ele entendeu
```

## Como rodar localmente

O servidor entrega estas telas como estão, sem build: `uv run --directory ../server atlas start` abre o Atlas em http://127.0.0.1:8000. Para trabalhar nelas pelo Vite, com a API rodando (`uv run --directory ../server atlas serve`):
```bash
npm install
npm run dev
```

O código não usa pacotes do npm nem recursos só do Vite (`import.meta.env` é opcional): os módulos rodam direto no navegador. Mantenha assim, para o `atlas start` seguir funcionando sem Node.js.

Sem a API, a interface abre do mesmo jeito e avisa que o servidor está offline; temas, percursos, sessões e o tutor dependem dela.

A fala (ler em voz alta, responder falando) usa o microfone: o navegador pede permissão na primeira gravação, e só funciona em `localhost` ou HTTPS. Os botões só aparecem se o servidor tem o reconhecedor de fala.

## Customização visual rápida

Toda a identidade visual (paleta de papel, cor de destaque, tipografia editorial e espaçamento) está centralizada em `src/styles/tokens.css`. Basta alterar as variáveis em `:root` para mudar o tema inteiro sem tocar nos componentes.

## Conectando seu modelo de IA

O modal **Configurar IA** escolhe o provedor e o modelo; a escolha é salva no servidor. Chaves de API e endereços ficam só em `server/.env`, nunca no navegador. Provedores: Mock, Anthropic Claude, Ollama local (API nativa), OpenAI-compatível (LM Studio, OpenRouter) e Google Gemini. Montar temas e preparar lições exige um provedor real.

## Próximos passos

1. **Faixas com nome em cirílico:** ler esses arquivos com outro extrator; o bsdtar do Windows não lê os nomes, e essas faixas ficam fora da escuta.
