"""SQLite: conexão e esquema.

O banco é um único arquivo local (data/atlas.db). Migrações simples via
PRAGMA user_version — cada entrada de MIGRATIONS é aplicada uma vez, em ordem. Uma migração que
começa com FK_OFF refaz uma tabela que outras referenciam: roda com as chaves estrangeiras
desligadas (senão o DROP apagaria em cascata) e confere a integridade antes de gravar.
"""

from __future__ import annotations

import sqlite3
import threading
from pathlib import Path

FK_OFF = "-- foreign_keys: off"

MIGRATIONS: list[str] = [
    # 1 — catálogo da biblioteca
    """
    CREATE TABLE scans (
        id INTEGER PRIMARY KEY,
        root TEXT NOT NULL,
        started_at TEXT NOT NULL,
        finished_at TEXT,
        files_seen INTEGER,
        materials INTEGER,
        analyzed INTEGER,
        error TEXT
    );

    CREATE TABLE materials (
        id INTEGER PRIMARY KEY,
        key TEXT NOT NULL UNIQUE,          -- estável entre varreduras: dir + radical normalizado
        title TEXT NOT NULL,
        collection TEXT NOT NULL,
        rel_dir TEXT NOT NULL,
        lang TEXT,                         -- ISO 639-3 da língua-alvo
        variety TEXT,                      -- variedade/dialeto (texto livre)
        meta_lang TEXT,                    -- língua de instrução (ISO 639-3)
        meta_lang_source TEXT,             -- 'rule' | 'heuristic'
        category TEXT NOT NULL,
        kind TEXT NOT NULL,                -- document | audio | video | images | archive
        format TEXT NOT NULL,              -- extensão do arquivo principal
        file_count INTEGER NOT NULL,
        size INTEGER NOT NULL,
        download TEXT NOT NULL,            -- complete | partial | empty
        fingerprint TEXT,                  -- do arquivo principal, quando completo
        has_audio INTEGER NOT NULL DEFAULT 0,
        pages INTEGER,
        text_layer TEXT,                   -- text | mixed | scan
        toc_entries INTEGER,
        doc_title TEXT,
        doc_author TEXT,
        analyzed_fingerprint TEXT,
        analysis_error TEXT,
        duplicate_of INTEGER REFERENCES materials(id) ON DELETE SET NULL,
        status TEXT NOT NULL,
        seen_scan INTEGER NOT NULL,
        updated_at TEXT NOT NULL
    );
    CREATE INDEX idx_materials_lang ON materials(lang);
    CREATE INDEX idx_materials_status ON materials(status);
    CREATE INDEX idx_materials_category ON materials(category);
    CREATE INDEX idx_materials_fingerprint ON materials(fingerprint);

    CREATE TABLE files (
        id INTEGER PRIMARY KEY,
        path TEXT NOT NULL UNIQUE,         -- relativo à raiz da biblioteca, com '/'
        dir TEXT NOT NULL,
        name TEXT NOT NULL,
        ext TEXT NOT NULL,
        kind TEXT NOT NULL,
        size INTEGER NOT NULL,
        mtime_ns INTEGER NOT NULL,
        download TEXT NOT NULL,
        fingerprint TEXT,
        material_id INTEGER REFERENCES materials(id) ON DELETE SET NULL,
        role TEXT,                         -- primary | alternate | companion | track | cover
        seen_scan INTEGER NOT NULL
    );
    CREATE INDEX idx_files_material ON files(material_id);

    CREATE VIRTUAL TABLE materials_fts USING fts5(
        title, collection, doc_title, doc_author,
        content='materials', content_rowid='id',
        tokenize='unicode61 remove_diacritics 2'
    );

    CREATE TABLE settings (
        key TEXT PRIMARY KEY,
        value TEXT NOT NULL
    );
    """,
    # 2 — conteúdo extraído: páginas (texto/OCR), sumário e busca no texto
    """
    ALTER TABLE materials ADD COLUMN extracted_fingerprint TEXT;
    ALTER TABLE materials ADD COLUMN extracted_at TEXT;
    ALTER TABLE materials ADD COLUMN extract_error TEXT;
    ALTER TABLE materials ADD COLUMN text_pages INTEGER;     -- páginas com texto (camada ou OCR)
    ALTER TABLE materials ADD COLUMN script_coverage REAL;   -- fração das letras na escrita da língua

    CREATE TABLE pages (
        id INTEGER PRIMARY KEY,
        material_id INTEGER NOT NULL REFERENCES materials(id) ON DELETE CASCADE,
        page INTEGER NOT NULL,             -- 1-based, na ordem do arquivo
        label TEXT,                        -- número impresso, quando o PDF define
        text TEXT NOT NULL DEFAULT '',     -- texto para leitura
        search TEXT NOT NULL DEFAULT '',   -- forma normalizada para a busca
        source TEXT NOT NULL,              -- text | ocr | none
        ocr_model TEXT,
        UNIQUE (material_id, page)
    );

    -- trigram: busca por substring em qualquer escrita (clíticos árabes, compostos noruegueses)
    CREATE VIRTUAL TABLE pages_fts USING fts5(
        search, content='pages', content_rowid='id',
        tokenize='trigram remove_diacritics 1'
    );
    CREATE TRIGGER pages_ai AFTER INSERT ON pages BEGIN
        INSERT INTO pages_fts(rowid, search) VALUES (new.id, new.search);
    END;
    CREATE TRIGGER pages_ad AFTER DELETE ON pages BEGIN
        INSERT INTO pages_fts(pages_fts, rowid, search) VALUES ('delete', old.id, old.search);
    END;
    CREATE TRIGGER pages_au AFTER UPDATE OF search ON pages BEGIN
        INSERT INTO pages_fts(pages_fts, rowid, search) VALUES ('delete', old.id, old.search);
        INSERT INTO pages_fts(rowid, search) VALUES (new.id, new.search);
    END;

    CREATE TABLE sections (
        id INTEGER PRIMARY KEY,
        material_id INTEGER NOT NULL REFERENCES materials(id) ON DELETE CASCADE,
        ord INTEGER NOT NULL,
        level INTEGER NOT NULL,
        title TEXT NOT NULL,
        page_start INTEGER,
        page_end INTEGER
    );
    CREATE INDEX idx_sections_material ON sections(material_id, ord);
    """,
    # 3 — temas: do livro ao exercício
    """
    CREATE TABLE topics (
        id INTEGER PRIMARY KEY,
        lang TEXT NOT NULL,
        request TEXT NOT NULL,             -- o que o usuário pediu, em linguagem natural
        title TEXT NOT NULL,
        summary TEXT,
        queries TEXT NOT NULL DEFAULT '[]',   -- JSON: termos de busca nos livros
        features TEXT NOT NULL DEFAULT '[]',  -- JSON: [{key, label}] traços anotados nos exemplos
        status TEXT NOT NULL,              -- new | building | ready | error
        error TEXT,
        model TEXT,                        -- provedor/modelo que extraiu
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    );

    -- páginas já consultadas para o tema (para buscar mais sem repetir)
    CREATE TABLE topic_pages (
        topic_id INTEGER NOT NULL REFERENCES topics(id) ON DELETE CASCADE,
        material_id INTEGER NOT NULL REFERENCES materials(id) ON DELETE CASCADE,
        page INTEGER NOT NULL,
        units INTEGER NOT NULL DEFAULT 0,
        error TEXT,
        PRIMARY KEY (topic_id, material_id, page)
    );

    -- unidades linguísticas extraídas das páginas, sempre com livro + página
    CREATE TABLE units (
        id INTEGER PRIMARY KEY,
        topic_id INTEGER NOT NULL REFERENCES topics(id) ON DELETE CASCADE,
        material_id INTEGER REFERENCES materials(id) ON DELETE SET NULL,
        page INTEGER,
        text TEXT NOT NULL,                -- forma na escrita da língua
        translit TEXT,
        label TEXT,                        -- o que a forma é (ex.: plural)
        related TEXT,                      -- JSON {label, text, translit}: forma relacionada
        gloss TEXT,                        -- glosa interlinear (Leipzig)
        translation TEXT,                  -- tradução em português
        note TEXT,
        features TEXT NOT NULL DEFAULT '{}',  -- JSON {key: value}
        evidence TEXT NOT NULL,            -- text | translit: o que foi achado na página
        hidden INTEGER NOT NULL DEFAULT 0,
        created_at TEXT NOT NULL
    );
    CREATE INDEX idx_units_topic ON units(topic_id);

    CREATE TABLE activities (
        id INTEGER PRIMARY KEY,
        topic_id INTEGER NOT NULL REFERENCES topics(id) ON DELETE CASCADE,
        kind TEXT NOT NULL,                -- discovery
        content TEXT NOT NULL,             -- JSON
        model TEXT,
        created_at TEXT NOT NULL
    );

    -- respostas do estudante (base da memória da Fase 4)
    CREATE TABLE attempts (
        id INTEGER PRIMARY KEY,
        topic_id INTEGER NOT NULL REFERENCES topics(id) ON DELETE CASCADE,
        unit_id INTEGER REFERENCES units(id) ON DELETE SET NULL,
        exercise TEXT NOT NULL,            -- transform | meaning | feature:<key> | discovery
        answer TEXT,
        correct INTEGER,                   -- 1 | 0 | NULL (resposta aberta)
        try_n INTEGER NOT NULL DEFAULT 1,
        created_at TEXT NOT NULL
    );
    CREATE INDEX idx_attempts_topic ON attempts(topic_id, created_at);
    """,
    # 4 — memória: sessões, notas das respostas e cartões de revisão espaçada (FSRS)
    """
    ALTER TABLE attempts ADD COLUMN session TEXT;   -- prática/revisão/descoberta a que a resposta pertence
    ALTER TABLE attempts ADD COLUMN mode TEXT NOT NULL DEFAULT 'practice';  -- practice | review | discovery
    ALTER TABLE attempts ADD COLUMN grade INTEGER;  -- 1 errou · 2 com pista · 3 de primeira; NULL se não final
    ALTER TABLE attempts ADD COLUMN elapsed_days REAL;  -- dias desde a resposta final anterior ao exemplo
    UPDATE attempts SET mode = 'discovery' WHERE exercise = 'discovery';
    UPDATE attempts SET grade = CASE
            WHEN correct = 1 AND try_n = 1 THEN 3
            WHEN correct = 1 THEN 2
            WHEN exercise <> 'transform' OR try_n >= 2 THEN 1
        END
        WHERE unit_id IS NOT NULL AND correct IS NOT NULL;

    -- estado de memória de cada exemplo praticado; derivado das respostas (reconstruível)
    CREATE TABLE cards (
        unit_id INTEGER PRIMARY KEY REFERENCES units(id) ON DELETE CASCADE,
        topic_id INTEGER NOT NULL REFERENCES topics(id) ON DELETE CASCADE,
        stability REAL NOT NULL,
        difficulty REAL NOT NULL,
        reps INTEGER NOT NULL,
        lapses INTEGER NOT NULL,
        last_review TEXT NOT NULL,
        due TEXT NOT NULL
    );
    CREATE INDEX idx_cards_due ON cards(due);
    """,
    # 5 — áudio: faixas dos cursos (soltas ou dentro de arquivos compactados)
    """
    -- arquivos já listados (reindexa quando tamanho ou data mudam)
    CREATE TABLE audio_sources (
        file_id INTEGER PRIMARY KEY REFERENCES files(id) ON DELETE CASCADE,
        material_id INTEGER NOT NULL REFERENCES materials(id) ON DELETE CASCADE,
        size INTEGER NOT NULL,
        mtime_ns INTEGER NOT NULL,
        tracks INTEGER NOT NULL DEFAULT 0,
        error TEXT,
        indexed_at TEXT NOT NULL
    );
    CREATE INDEX idx_audio_sources_material ON audio_sources(material_id);

    CREATE TABLE tracks (
        id INTEGER PRIMARY KEY,
        material_id INTEGER NOT NULL REFERENCES materials(id) ON DELETE CASCADE,
        file_id INTEGER NOT NULL REFERENCES files(id) ON DELETE CASCADE,
        entry TEXT,                        -- caminho dentro do arquivo compactado; NULL = o próprio arquivo
        ord INTEGER NOT NULL,              -- ordem no material (disco, nome natural)
        title TEXT NOT NULL,
        disc INTEGER,
        num INTEGER,                       -- número da faixa no disco (do nome, ou a posição)
        lesson INTEGER,                    -- lição/unidade indicada no nome do arquivo
        ext TEXT NOT NULL,
        size INTEGER
    );
    CREATE INDEX idx_tracks_material ON tracks(material_id, ord);
    """,
    # 6 — escuta: transcrição das faixas (fala local) e trechos em que cada exemplo é dito
    """
    -- chave = arquivo + entrada + tamanho + data, a mesma do cache de áudio: sobrevive à
    -- reindexação das faixas (que recria os ids)
    CREATE TABLE transcripts (
        key TEXT PRIMARY KEY,
        material_id INTEGER NOT NULL REFERENCES materials(id) ON DELETE CASCADE,
        file_id INTEGER NOT NULL REFERENCES files(id) ON DELETE CASCADE,
        entry TEXT,
        lang TEXT NOT NULL,                -- código do Whisper usado (ar, no…)
        model TEXT NOT NULL,
        duration REAL,
        words TEXT,                        -- JSON [[início, fim, palavra, probabilidade], …]
        error TEXT,
        created_at TEXT NOT NULL
    );
    CREATE INDEX idx_transcripts_material ON transcripts(material_id);

    CREATE TABLE clips (
        id INTEGER PRIMARY KEY,
        unit_id INTEGER NOT NULL REFERENCES units(id) ON DELETE CASCADE,
        transcript TEXT NOT NULL REFERENCES transcripts(key) ON DELETE CASCADE,
        start REAL NOT NULL,
        end REAL NOT NULL,
        heard TEXT NOT NULL,               -- palavras reconhecidas no trecho
        score REAL NOT NULL,               -- semelhança entre a forma e o que foi ouvido (0–1)
        prob REAL,                         -- confiança média do reconhecimento
        linked INTEGER NOT NULL DEFAULT 0, -- a faixa é ligada à página do exemplo
        rejected INTEGER NOT NULL DEFAULT 0,  -- o estudante marcou "o trecho não tem essa forma"
        created_at TEXT NOT NULL,
        UNIQUE (unit_id, transcript, start)
    );
    CREATE INDEX idx_clips_unit ON clips(unit_id);
    """,
    # 7 — encerramento das investigações e perfil de cada língua
    """
    -- investigações encerradas: o que aconteceu em cada etapa e o balanço do tutor
    CREATE TABLE sessions (
        id TEXT PRIMARY KEY,               -- o mesmo id das respostas (attempts.session)
        topic_id INTEGER NOT NULL REFERENCES topics(id) ON DELETE CASCADE,
        mode TEXT NOT NULL,                -- discovery
        started_at TEXT NOT NULL,
        ended_at TEXT NOT NULL,
        steps TEXT NOT NULL,               -- JSON [{title, instruction, forms, hints, answer, tutor}]
        summary TEXT,                      -- JSON {discoveries, demonstrated, introduced, difficulties}
        model TEXT,                        -- provedor/modelo do balanço (NULL = sem interpretação)
        error TEXT
    );
    CREATE INDEX idx_sessions_topic ON sessions(topic_id, ended_at);

    -- o que o estudante quer com cada língua (texto livre)
    CREATE TABLE lang_profiles (
        lang TEXT PRIMARY KEY,
        goals TEXT NOT NULL DEFAULT '',
        updated_at TEXT NOT NULL
    );
    """,
    # 8: tarefas em segundo plano no banco (atlas/jobs.py) e a investigação guardada a cada passo
    #    (learn/sessions.py): a sessão nasce no servidor, e o balanço vira uma tarefa
    """
    CREATE TABLE jobs (
        id INTEGER PRIMARY KEY,
        kind TEXT NOT NULL,                -- scan | extract | topic | listen | closing
        lane TEXT NOT NULL,                -- library | model (uma tarefa por vez em cada fila)
        status TEXT NOT NULL,              -- queued | running | done | error | cancelled | interrupted
        params TEXT NOT NULL DEFAULT '{}', -- JSON
        topic_id INTEGER,
        session_id TEXT,
        stage TEXT,
        done INTEGER NOT NULL DEFAULT 0,
        total INTEGER NOT NULL DEFAULT 0,
        result TEXT,                       -- JSON
        error TEXT,
        created_at TEXT NOT NULL,
        started_at TEXT,
        finished_at TEXT
    );
    CREATE INDEX idx_jobs_lane ON jobs(lane, status, id);
    CREATE INDEX idx_jobs_kind ON jobs(kind, status, id);

    CREATE TABLE sessions_new (
        id TEXT PRIMARY KEY,               -- o mesmo id das respostas (attempts.session)
        topic_id INTEGER NOT NULL REFERENCES topics(id) ON DELETE CASCADE,
        mode TEXT NOT NULL,                -- discovery
        status TEXT NOT NULL,              -- active | closing | closed
        started_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        ended_at TEXT,
        activity TEXT,                     -- JSON: a atividade como estava no começo da sessão
        step_index INTEGER NOT NULL DEFAULT 0,
        hints INTEGER NOT NULL DEFAULT 0,  -- pistas abertas na etapa atual
        answers TEXT NOT NULL DEFAULT '[]',-- JSON [{step, answer, hints, tutor, failed, sources, at}]
        steps TEXT,                        -- JSON: as etapas como o balanço as leu
        summary TEXT,                      -- JSON {discoveries, demonstrated, introduced, difficulties}
        model TEXT,
        error TEXT
    );
    INSERT INTO sessions_new (id, topic_id, mode, status, started_at, updated_at, ended_at, steps, summary, model, error)
        SELECT id, topic_id, mode, 'closed', started_at, ended_at, ended_at, steps, summary, model, error FROM sessions;
    DROP TABLE sessions;
    ALTER TABLE sessions_new RENAME TO sessions;
    CREATE INDEX idx_sessions_topic ON sessions(topic_id, status, ended_at);
    """,
    # 9: percursos (aprendizagem progressiva): as lições de um livro de curso viram temas do tipo
    #    "lesson" (learn/paths.py, learn/lessons.py), lidos em sessões de leitura com glosas
    """
    CREATE TABLE paths (
        id INTEGER PRIMARY KEY,
        lang TEXT NOT NULL,
        material_id INTEGER NOT NULL UNIQUE REFERENCES materials(id) ON DELETE CASCADE,
        title TEXT NOT NULL,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    );

    ALTER TABLE topics ADD COLUMN kind TEXT NOT NULL DEFAULT 'phenomenon';  -- phenomenon | lesson
    ALTER TABLE topics ADD COLUMN path_id INTEGER REFERENCES paths(id) ON DELETE CASCADE;
    ALTER TABLE topics ADD COLUMN lesson INTEGER;                           -- número da lição no livro
    CREATE UNIQUE INDEX idx_topics_lesson ON topics(path_id, lesson) WHERE path_id IS NOT NULL;

    -- glosas do tutor para palavras dos textos de uma lição (as do livro vêm do vocabulário)
    CREATE TABLE glosses (
        topic_id INTEGER NOT NULL REFERENCES topics(id) ON DELETE CASCADE,
        key TEXT NOT NULL,                 -- forma normalizada da palavra
        data TEXT NOT NULL,                -- JSON {word, lemma, translation, note}
        model TEXT,
        created_at TEXT NOT NULL,
        PRIMARY KEY (topic_id, key)
    );

    -- palavras consultadas durante a leitura (entram no balanço)
    ALTER TABLE sessions ADD COLUMN lookups TEXT NOT NULL DEFAULT '[]';
    """,
    # 10: configuração da sessão — a duração escolhida ao começar (5, 10 ou 20 minutos)
    """
    ALTER TABLE sessions ADD COLUMN minutes INTEGER;
    """,
    # 11: fala (learn/speaking.py) — respostas ditas em voz alta e a leitura em voz alta das
    #     linhas de uma lição (só o que o reconhecedor entendeu; a gravação não é guardada)
    """
    ALTER TABLE attempts ADD COLUMN spoken INTEGER NOT NULL DEFAULT 0;
    ALTER TABLE sessions ADD COLUMN spoken TEXT NOT NULL DEFAULT '[]';
    """,
    # 12: percursos a partir de um tema (learn/topic_paths.py): a exploração vira uma sequência de
    #     temas (o modelo propõe os passos, o código confere que os livros tratam de cada um). Um
    #     percurso agora é de um livro de curso (kind "course") ou de um tema (kind "topic"); os
    #     passos apontam para temas comuns, que continuam existindo se o percurso for apagado.
    FK_OFF + """
    CREATE TABLE path_steps (
        path_id INTEGER NOT NULL REFERENCES paths(id) ON DELETE CASCADE,
        n INTEGER NOT NULL,                -- ordem no percurso, de 1
        role TEXT NOT NULL,                -- base | tema | extensao
        title TEXT NOT NULL,
        request TEXT NOT NULL,             -- o pedido com que o tema do passo é montado
        why TEXT,                          -- o que o passo retoma ou prepara (do modelo)
        queries TEXT NOT NULL DEFAULT '[]',-- JSON: termos buscados nos livros para conferir o passo
        pages INTEGER NOT NULL DEFAULT 0,  -- páginas dos livros que tratam do passo (conferido)
        books INTEGER NOT NULL DEFAULT 0,
        chapter TEXT,                      -- JSON {material_id, book, title, page, label}: capítulo de gramática
        topic_id INTEGER REFERENCES topics(id) ON DELETE SET NULL,
        PRIMARY KEY (path_id, n)
    );

    CREATE TABLE paths_new (
        id INTEGER PRIMARY KEY,
        lang TEXT NOT NULL,
        kind TEXT NOT NULL DEFAULT 'course',  -- course | topic
        material_id INTEGER UNIQUE REFERENCES materials(id) ON DELETE CASCADE,  -- course: o livro
        topic_id INTEGER REFERENCES topics(id) ON DELETE SET NULL,              -- topic: a exploração de origem
        title TEXT NOT NULL,
        summary TEXT,
        status TEXT NOT NULL DEFAULT 'ready', -- planning | ready | error (percurso de tema)
        error TEXT,
        model TEXT,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    );
    INSERT INTO paths_new (id, lang, material_id, title, created_at, updated_at)
        SELECT id, lang, material_id, title, created_at, updated_at FROM paths;
    DROP TABLE paths;
    ALTER TABLE paths_new RENAME TO paths;
    CREATE UNIQUE INDEX idx_paths_topic ON paths(topic_id) WHERE topic_id IS NOT NULL;
    CREATE INDEX idx_path_steps_topic ON path_steps(topic_id);
    """,
    # 13: pertinência dos exemplos (learn/relevance.py): o plano do tema diz o que é a forma do
    #     exemplo e que fenômenos vizinhos não entram; o código põe de lado (oculta, com o motivo)
    #     o exemplo que a página mostra sob um fenômeno vizinho, o que o próprio rótulo diz ser
    #     outra coisa e a forma de base listada como exemplo. O estudante pode confirmar um deles.
    """
    ALTER TABLE topics ADD COLUMN scope TEXT;           -- JSON {form_label, base_label, contrasts: [{label, terms}]}
    ALTER TABLE units ADD COLUMN doubt TEXT;            -- por que a conferência pôs o exemplo de lado
    ALTER TABLE units ADD COLUMN confirmed INTEGER NOT NULL DEFAULT 0;  -- o estudante disse que é do tema
    """,
    # 14: escuta das lições (learn/lesson_audio.py): o trecho da gravação do curso em que cada linha
    #     dos textos de uma lição é dita, achado pelo alinhamento do texto com a transcrição; e o
    #     ditado na leitura (a última tentativa de cada linha fica na sessão)
    """
    CREATE TABLE line_clips (
        id INTEGER PRIMARY KEY,
        topic_id INTEGER NOT NULL REFERENCES topics(id) ON DELETE CASCADE,
        text_key TEXT NOT NULL,            -- o texto da lição, pelas linhas (lesson_audio.text_key)
        line_key TEXT NOT NULL,            -- a linha, comparável (lessons.line_key)
        transcript TEXT NOT NULL REFERENCES transcripts(key) ON DELETE CASCADE,
        start REAL NOT NULL,
        end REAL NOT NULL,
        heard TEXT NOT NULL,               -- o que o reconhecedor ouviu no trecho
        share REAL NOT NULL,               -- fração das palavras da linha achadas, na ordem
        rejected INTEGER NOT NULL DEFAULT 0,  -- o estudante disse que o áudio não é deste texto
        created_at TEXT NOT NULL
    );
    CREATE INDEX idx_line_clips_topic ON line_clips(topic_id, text_key);
    ALTER TABLE sessions ADD COLUMN dictation TEXT NOT NULL DEFAULT '[]';
    """,
    # 15: pontos da lição (learn/lesson_points.py): as seções de gramática, de uso e de pronúncia
    #     de uma lição, com o título do livro e exemplos conferidos nas páginas; um ponto de
    #     gramática pode virar um tema de exploração (o tema continua se a lição for apagada)
    """
    CREATE TABLE lesson_points (
        id INTEGER PRIMARY KEY,
        topic_id INTEGER NOT NULL REFERENCES topics(id) ON DELETE CASCADE,   -- a lição
        n INTEGER NOT NULL,                -- a ordem no livro
        kind TEXT NOT NULL,                -- grammar | use | pronunciation
        heading TEXT NOT NULL,             -- o título da seção, como está no livro
        title TEXT NOT NULL,               -- o nome em português (do modelo)
        summary TEXT NOT NULL DEFAULT '',  -- a regra, resumida pelo modelo (não conferida)
        page INTEGER NOT NULL,             -- a página do título
        examples TEXT NOT NULL DEFAULT '[]',  -- JSON [{text, translation, page}], achados nas páginas
        point_topic_id INTEGER REFERENCES topics(id) ON DELETE SET NULL,  -- o tema de exploração
        created_at TEXT NOT NULL,
        UNIQUE (topic_id, n)
    );
    CREATE INDEX idx_lesson_points_topic ON lesson_points(point_topic_id);
    """,
    # 16: três línguas (Fase 15, learn/support.py): o que o tutor escreveu fica marcado com a língua
    #     de apoio em que foi feito (até aqui, sempre português, que continua sendo a interface de
    #     quem já usava o Isogloss); as traduções para as outras línguas ficam em support_texts, e as
    #     glosas passam a ser por língua
    """
    INSERT OR IGNORE INTO settings (key, value) SELECT 'ui_lang', 'pt' WHERE EXISTS (SELECT 1 FROM topics);
    ALTER TABLE topics ADD COLUMN support_lang TEXT NOT NULL DEFAULT 'pt';
    ALTER TABLE sessions ADD COLUMN summary_lang TEXT;
    ALTER TABLE paths ADD COLUMN support_lang TEXT NOT NULL DEFAULT 'pt';
    UPDATE sessions SET summary_lang = 'pt' WHERE summary IS NOT NULL;

    CREATE TABLE glosses_new (
        topic_id INTEGER NOT NULL REFERENCES topics(id) ON DELETE CASCADE,
        key TEXT NOT NULL,
        lang TEXT NOT NULL,                -- a língua de apoio da glosa
        data TEXT NOT NULL,                -- JSON {word, lemma, translation, note}
        model TEXT,
        created_at TEXT NOT NULL,
        PRIMARY KEY (topic_id, key, lang)
    );
    INSERT INTO glosses_new (topic_id, key, lang, data, model, created_at)
        SELECT topic_id, key, 'pt', data, model, created_at FROM glosses;
    DROP TABLE glosses;
    ALTER TABLE glosses_new RENAME TO glosses;

    -- traduções do que o tutor escreveu: {texto original: tradução}, por tema, balanço ou percurso
    CREATE TABLE support_texts (
        kind TEXT NOT NULL,                -- topic | session | path
        ref TEXT NOT NULL,                 -- o id do tema, da sessão ou do percurso
        lang TEXT NOT NULL,
        data TEXT NOT NULL,
        model TEXT,
        created_at TEXT NOT NULL,
        PRIMARY KEY (kind, ref, lang)
    );
    CREATE TRIGGER support_texts_topic AFTER DELETE ON topics BEGIN
        DELETE FROM support_texts WHERE kind = 'topic' AND ref = CAST(old.id AS TEXT);
    END;
    CREATE TRIGGER support_texts_session AFTER DELETE ON sessions BEGIN
        DELETE FROM support_texts WHERE kind = 'session' AND ref = old.id;
    END;
    CREATE TRIGGER support_texts_path AFTER DELETE ON paths BEGIN
        DELETE FROM support_texts WHERE kind = 'path' AND ref = CAST(old.id AS TEXT);
    END;
    """,
    # 17: Language-DB-V1 (Fase 16, atlas/ldb): a coleção pública de fontes abertas, ao lado dos
    #     livros. Cada fonte vira materiais (origin = 'ldb') com páginas, como um livro, e cada
    #     página guarda os itens citáveis (uma frase do Tatoeba, uma frase de um treebank, um artigo
    #     numa revisão) com licença, autor e endereço; o exemplo de um tema aponta para o item em
    #     que foi achado (units.item_id)
    """
    ALTER TABLE materials ADD COLUMN origin TEXT NOT NULL DEFAULT 'library';  -- library | ldb

    CREATE TABLE ldb_sources (
        id TEXT PRIMARY KEY,               -- tatoeba | ud | wikipedia
        name TEXT NOT NULL,
        version TEXT NOT NULL,             -- a versão fixa (a semana do export, a tag, as revisões)
        license TEXT NOT NULL,             -- a da fonte; cada item traz a sua
        license_url TEXT,
        attribution TEXT NOT NULL,
        homepage TEXT,
        built_at TEXT NOT NULL
    );

    CREATE TABLE items (
        id INTEGER PRIMARY KEY,
        material_id INTEGER NOT NULL REFERENCES materials(id) ON DELETE CASCADE,
        page INTEGER NOT NULL,
        span_start INTEGER NOT NULL,       -- o trecho do item no texto da página
        span_end INTEGER NOT NULL,
        source TEXT NOT NULL,              -- ldb_sources.id
        ref TEXT NOT NULL,                 -- o nº da frase, o sent_id, o artigo e a revisão
        license TEXT NOT NULL,
        author TEXT,
        url TEXT,
        data TEXT                          -- JSON: traduções, anotação
    );
    CREATE INDEX idx_items_page ON items(material_id, page);

    ALTER TABLE units ADD COLUMN item_id INTEGER REFERENCES items(id) ON DELETE SET NULL;
    """,
]


def _after_migration(conn: sqlite3.Connection, version: int) -> None:
    if version == 4:
        from .learn.memory import rebuild_cards  # importação tardia: memory usa o esquema

        rebuild_cards(conn)


def connect(db_path: Path) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path, check_same_thread=False, timeout=30)
    conn.row_factory = sqlite3.Row
    with _MIGRATE_LOCK:  # num banco novo, a troca para WAL também não pode ser simultânea
        conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    migrate(conn)
    return conn


_MIGRATE_LOCK = threading.Lock()


def migrate(conn: sqlite3.Connection) -> None:
    """Aplica as migrações pendentes, uma transação por migração.

    O servidor abre uma conexão por requisição: o lock evita que requisições simultâneas
    apliquem a mesma migração, e BEGIN IMMEDIATE + releitura da versão cobrem outro processo
    (a CLI) migrando ao mesmo tempo.
    """
    with _MIGRATE_LOCK:
        while (version := conn.execute("PRAGMA user_version").fetchone()[0]) < len(MIGRATIONS):
            i = version + 1
            script = MIGRATIONS[version]
            fk_off = script.startswith(FK_OFF)
            try:
                if fk_off:
                    conn.execute("PRAGMA foreign_keys=OFF")  # só vale fora de uma transação
                    conn.executescript(f"BEGIN IMMEDIATE;\n{script}")
                    if bad := conn.execute("PRAGMA foreign_key_check").fetchall():
                        raise sqlite3.IntegrityError(f"Migração {i}: chaves estrangeiras quebradas em {bad[0][0]}")
                    conn.execute(f"PRAGMA user_version = {i}")
                    conn.execute("COMMIT")
                else:
                    conn.executescript(f"BEGIN IMMEDIATE;\n{script}\nPRAGMA user_version = {i};\nCOMMIT;")
            except sqlite3.Error:
                if conn.in_transaction:
                    conn.execute("ROLLBACK")
                if conn.execute("PRAGMA user_version").fetchone()[0] >= i:
                    continue  # outro processo aplicou esta migração antes
                raise
            finally:
                if fk_off:
                    conn.execute("PRAGMA foreign_keys=ON")
            _after_migration(conn, i)


def get_setting(conn: sqlite3.Connection, key: str, default: str | None = None) -> str | None:
    row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    return row["value"] if row else default


def set_setting(conn: sqlite3.Connection, key: str, value: str) -> None:
    with conn:
        conn.execute(
            "INSERT INTO settings(key, value) VALUES(?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, value),
        )
