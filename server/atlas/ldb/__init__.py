"""Language-DB-V1 (Fase 16): a coleção pública, montada só com fontes abertas.

Cada fonte (sources.py) tem uma versão fixa e arquivos com soma de verificação (lock.json):
`isogloss ldb fetch` baixa e confere (fetch.py), `isogloss ldb build` lê os arquivos baixados e grava
no banco (store.py). Uma fonte vira materiais como os livros da biblioteca (`origin = 'ldb'`),
com páginas, e cada página guarda os itens citáveis, com licença, autor e endereço: a busca, a
montagem dos temas e a conferência dos exemplos valem para ela como para um livro, e cada exemplo
achado cita o item ("Tatoeba nº 12345 · CC BY 2.0 FR").

Nada da biblioteca pessoal entra aqui: os arquivos vêm só dos endereços listados em sources.py.
"""
