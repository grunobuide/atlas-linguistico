# Atlas Linguístico Pessoal — Briefing de UX/UI

## Contexto do produto

O Atlas Linguístico Pessoal é um aplicativo web de aprendizagem autodirigida de línguas, apoiado por inteligência artificial.

Seu diferencial é combinar exploração linguística livre, percursos progressivos de aprendizagem e uma memória pedagógica baseada em evidências.

O público inicial é um linguista com experiência no estudo de diversos idiomas, interessado tanto em adquirir competências comunicativas quanto em investigar estruturas linguísticas.

O aplicativo deverá futuramente funcionar para outros perfis de estudantes, mas o protótipo não precisa contemplar onboarding generalista.

## Princípios de experiência

- Priorizar curiosidade e descoberta em vez de gamificação.
- Permitir começar uma sessão em poucos cliques.
- Oferecer sessões curtas, de 5, 10 ou 20 minutos.
- Não utilizar streaks, rankings ou metas compulsórias.
- Valorizar a formulação de hipóteses e a aprendizagem ativa.
- Manter o histórico acessível, mas não transformar a interface num dashboard excessivamente analítico.
- Preservar a liberdade do usuário para escolher idiomas e atividades.

## Modos de aprendizagem

**Exploração:** atividades independentes de descoberta de fenômenos linguísticos, com dados, hipóteses e exercícios de análise.

**Aprendizagem progressiva:** atividades vinculadas ao desenvolvimento cumulativo de leitura, escuta, escrita, fala e conhecimento gramatical.

Os modos coexistem. O usuário pode alternar livremente entre eles e transformar uma exploração em percurso progressivo.

## Comportamento do tutor

O tutor é reativo, com iniciativa moderada.

Ele conduz as atividades escolhidas pelo usuário, oferece feedback, adapta a dificuldade e eventualmente sugere revisões ou próximos desafios.

Deve evitar revelar imediatamente as respostas a problemas de descoberta.

A interface deve favorecer uma interação por vez, com espaço para respostas abertas, pistas opcionais e apresentação gradual de novos dados.

## Telas para prototipação

### 1. Home

Objetivo: permitir iniciar ou retomar uma atividade imediatamente.

Componentes:
- Saudação discreta.
- Atividade recomendada para continuar.
- Ação "Explorar uma língua".
- Ação "Meus idiomas".
- Acesso à biblioteca.
- Acesso ao histórico e ao mapa de aprendizagem.

### 2. Configuração de sessão

Objetivo: permitir escolher uma experiência com mínima fricção.

Parâmetros:
- Idioma específico ou escolha surpresa.
- Exploração ou aprendizagem progressiva.
- Duração aproximada.
- Tema opcional, informado em linguagem natural.

O usuário deve conseguir iniciar sem preencher todos os parâmetros.

### 3. Sessão interativa

Esta é a tela principal do produto.

Componentes:
- Idioma e tema atuais.
- Apresentação clara de dados linguísticos.
- Campo de resposta aberta.
- Botão para solicitar pista.
- Histórico de interações anteriores, acessível sem dominar a tela.
- Indicador discreto de etapa da atividade.
- Ações para interromper, retomar ou encerrar a sessão.
- Referências aos materiais utilizados, quando disponíveis.

**Exemplo de interação:** o tutor apresenta quatro frases em basco e solicita uma hipótese sobre a distribuição de marcadores morfológicos. Após a resposta, apresenta novos dados para testar a hipótese, antes de fornecer a análise gramatical.

### 4. Encerramento de sessão

Apresentar:
- Descobertas e conteúdos trabalhados.
- Conhecimentos demonstrados pelo usuário.
- Conhecimentos introduzidos, mas ainda não demonstrados independentemente.
- Eventuais dificuldades observadas.
- Sugestão de próxima atividade.
- Possibilidade de corrigir uma interpretação do tutor.

Evitar notas globais de desempenho sem evidências suficientes.

### 5. Perfil do idioma

Apresentar:
- Histórico de sessões.
- Interesses e objetivos.
- Competências comunicativas observadas.
- Conhecimentos linguísticos trabalhados.
- Atividades disponíveis para retomar ou aprofundar.
- Materiais relacionados.

Não utilizar um único nível global como representação completa do conhecimento do estudante.

### 6. Memória e mapa de aprendizagem

Criar uma visualização compreensível de conceitos, habilidades e evidências.

Diferenciar claramente:
- Conteúdo apresentado.
- Conteúdo praticado com auxílio.
- Conhecimento demonstrado independentemente.
- Conhecimento recuperado após intervalo.

Permitir visualizar quais sessões sustentam cada avaliação.

### 7. Biblioteca — versão preliminar

Criar uma interface de catálogo, inicialmente com dados simulados.

Permitir visualizar materiais por idioma, tipo e assunto.

Prever estados de material pendente de processamento e material disponível para consulta.

A integração real com PDFs não faz parte deste protótipo.

## Direção visual

Design editorial, limpo e contemporâneo.

Referências conceituais: um atlas, um caderno de pesquisa e uma biblioteca acadêmica, mas sem aparência antiquada.

Preferências:
- Tipografia bastante legível.
- Espaço generoso para exemplos linguísticos.
- Suporte a alfabetos diferentes e escrita da direita para a esquerda.
- Interface inicialmente em português brasileiro.
- Cores discretas, com uma cor de destaque.
- Layout responsivo para desktop e celular.
- Boa diferenciação entre dados linguísticos, traduções, glosas, explicações e respostas do estudante.

Evitar estética de aplicativo infantil e excesso de cartões, medalhas e indicadores de produtividade.

## Escopo do protótipo

Construir um fluxo navegável entre as telas principais utilizando dados simulados.

Não é necessário implementar autenticação, banco de dados ou integração real com modelos de IA.

A sessão demonstrativa deve simular uma interação completa: iniciar, responder a um exercício, receber uma intervenção, concluir e visualizar uma atualização da memória.

Priorizar a experiência de aprendizagem sobre telas administrativas.

## Entregáveis esperados

Produzir:
- Mapa de navegação.
- Protótipo responsivo navegável.
- Componentes reutilizáveis.
- Estados de interação relevantes.
- Breve justificativa das principais decisões de UX.

O resultado deve ajudar a validar a experiência do produto antes da implementação técnica.