<start> ::= <scenario>

<scenario> ::= <slowloris_scenario> | <slowread_scenario> | <slowpost_scenario>

<slowloris_scenario> ::= "{\"attack_type\": \"slowloris\", \"num_connections\": " <num_connections> ", \"rate\": " <rate> ", \"header_interval\": " <header_interval> ", \"headers\": " <headers_obj> ", \"attacker\": \"" <attacker> "\", \"target_server\": \"" <target_server> "\", \"duration_s\": " <duration_s> "}"

<slowread_scenario> ::= "{\"attack_type\": \"slowread\", \"num_connections\": " <num_connections> ", \"rate\": " <rate> ", \"window_size\": " <window_size> ", \"read_interval\": " <read_interval> ", \"read_chunk_size\": " <read_chunk_size> ", \"headers\": " <headers_obj> ", \"attacker\": \"" <attacker> "\", \"target_server\": \"" <target_server> "\", \"duration_s\": " <duration_s> "}"

<slowpost_scenario> ::= "{\"attack_type\": \"slowpost\", \"num_connections\": " <num_connections> ", \"rate\": " <rate> ", \"content_length\": " <content_length> ", \"chunk_interval\": " <chunk_interval> ", \"chunk_size\": " <chunk_size> ", \"headers\": " <headers_obj> ", \"attacker\": \"" <attacker> "\", \"target_server\": \"" <target_server> "\", \"duration_s\": " <duration_s> "}"

<num_connections> ::= r'[1-9][0-9]{0,3}'
<rate> ::= r'[1-9][0-9]{0,2}'
<header_interval> ::= r'[1-9]' | r'[12][0-9]' | '30'
<duration_s> ::= r'[5-9]' | r'[1-9][0-9]' | r'[12][0-9][0-9]' | '300'

<attacker> ::= "h1" | "h2"
<target_server> ::= "python" | "php" | "java" | "nodejs" | "deno" | "bun"

<window_size> ::= r'[1-9][0-9]{0,4}'
<read_interval> ::= r'[1-9]' | r'[12][0-9]' | '30'
<read_chunk_size> ::= r'[1-9][0-9]{0,2}'

<content_length> ::= r'[1-9][0-9]{3,6}'
<chunk_interval> ::= r'[1-9]' | r'[12][0-9]' | '30'
<chunk_size> ::= r'[1-9][0-9]{0,2}'

<header_name> ::= "User-Agent" | "X-Custom-Header" | "Accept" | "Accept-Language" | "X-a" | "Referer" | "X-Requested-With" | "X-Forwarded-For" | "Cache-Control" | "Cookie"
<header_value> ::= r'[A-Za-z0-9 ._/;:=-]{1,40}'
<header_pair> ::= "\"" <header_name> "\": \"" <header_value> "\""
<more_headers> ::= "" | ", " <header_pair> <more_headers>
<headers_obj> ::= "{" <header_pair> <more_headers> "}"

where int(<num_connections>) >= 1 and int(<num_connections>) <= 5000
where int(<rate>) >= 1 and int(<rate>) <= 200
where int(<header_interval>) >= 1 and int(<header_interval>) <= 30
where int(<duration_s>) >= 5 and int(<duration_s>) <= 300
where int(<window_size>) >= 1
where int(<read_interval>) >= 1 and int(<read_interval>) <= 30
where int(<read_chunk_size>) >= 1
where int(<content_length>) >= 1000
where int(<chunk_interval>) >= 1 and int(<chunk_interval>) <= 30
where int(<chunk_size>) >= 1
