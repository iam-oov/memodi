CREATE OR REPLACE FUNCTION update_search_vector()
RETURNS TRIGGER AS $$
BEGIN
    NEW.search_vector :=
        setweight(to_tsvector('simple', COALESCE(NEW.title, '')), 'A') ||
        setweight(
            to_tsvector(
                'simple',
                COALESCE(NEW.topic_key, '') || ' ' ||
                translate(COALESCE(NEW.topic_key, ''), '/_-', '   ')
            ),
            'B'
        ) ||
        setweight(to_tsvector('simple', COALESCE(NEW.content, '')), 'C');
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

UPDATE observations
SET search_vector =
    setweight(to_tsvector('simple', COALESCE(title, '')), 'A') ||
    setweight(
        to_tsvector(
            'simple',
            COALESCE(topic_key, '') || ' ' ||
            translate(COALESCE(topic_key, ''), '/_-', '   ')
        ),
        'B'
    ) ||
    setweight(to_tsvector('simple', COALESCE(content, '')), 'C');
