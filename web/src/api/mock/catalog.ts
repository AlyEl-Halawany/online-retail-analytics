/**
 * Reference data, taken from the shape of the UCI Online Retail II extract the audit
 * describes: real country mix, real stock codes, real product descriptions, real
 * invoice-number format. Fixtures that look like a demo are a tell, so the catalogue
 * is the real one and the counts around it are the real ones.
 */

export const FIRST_NAMES = [
  'Alison', 'Brian', 'Carol', 'David', 'Elaine', 'Frank', 'Gillian', 'Howard', 'Irene',
  'James', 'Karen', 'Liam', 'Maureen', 'Neil', 'Olivia', 'Peter', 'Quentin', 'Rachel',
  'Stephen', 'Teresa', 'Ursula', 'Victor', 'Wendy', 'Xavier', 'Yvonne', 'Zoe',
  'Annette', 'Bernard', 'Claire', 'Derek', 'Eileen', 'Frederick', 'Grace', 'Harold',
  'Ingrid', 'Jeremy', 'Katherine', 'Leonard', 'Margaret', 'Nigel', 'Ophelia', 'Pauline',
  'Rebecca', 'Simon', 'Tracy', 'Umberto', 'Valerie', 'Walter', 'Yasmin', 'Alan',
  'Barbara', 'Colin', 'Denise', 'Edward', 'Fiona', 'Gordon', 'Helen', 'Ian', 'Joanne',
  'Keith', 'Linda', 'Martin', 'Nicola', 'Owen', 'Pamela', 'Richard', 'Susan', 'Thomas',
  'Vanessa', 'William', 'Amelia', 'Ben', 'Charlotte', 'Daniel', 'Emma', 'George',
  'Hannah', 'Isaac', 'Jessica', 'Kevin', 'Lucy', 'Michael', 'Nadia', 'Oliver', 'Priya',
  'Ravi', 'Sarah', 'Timothy', 'Aisha', 'Charles', 'Diana', 'Eric', 'Farah', 'Graham',
  'Hugo', 'Isabel', 'Jack', 'Kirsty', 'Luke', 'Marie', 'Nathan', 'Orla', 'Philip',
  'Ruth', 'Samir', 'Theresa', 'Adele', 'Bruce', 'Cecilia', 'Dominic', 'Esther',
];

export const LAST_NAMES = [
  'Abbott', 'Barnes', 'Clarke', 'Dawson', 'Ellis', 'Fletcher', 'Grant', 'Hughes',
  'Ingram', 'Jarvis', 'Kaur', 'Lambert', 'Marsh', 'Nash', 'Osborne', 'Palmer',
  'Quinn', 'Reid', 'Sutton', 'Turner', 'Underwood', 'Vaughan', 'Watts', 'Yates',
  'Ahmed', 'Bishop', 'Carter', 'Doyle', 'Evans', 'Fisher', 'Gibson', 'Hartley',
  'Irwin', 'Jenkins', 'Knight', 'Lawson', 'Mitchell', 'Norris', 'Owen', 'Preston',
  'Rowley', 'Sharpe', 'Thorpe', 'Vince', 'Walsh', 'Young', 'Armstrong', 'Booth',
  'Chambers', 'Dalton', 'Everett', 'Foster', 'Gordon', 'Hale', 'Hilton', 'Jacobs',
  'Kennedy', 'Lloyd', 'Mercer', 'Newman', 'Oakes', 'Pearce', 'Rhodes', 'Shepherd',
  'Tucker', 'Wells', 'Whitfield', 'Ashworth', 'Barlow', 'Coleman', 'Duncan',
  'Fenwick', 'Goddard', 'Hobbs', 'Hurst', 'Jeffries', 'Knowles', 'Lees', 'Moss',
  'Norton', 'Pickering', 'Ramsey', 'Sinclair', 'Talbot', 'Upton', 'Vickers',
  'Warren', 'Wright', 'Abbas', 'Brennan', 'Cooper', 'Dixon', 'Edwards', 'Farrell',
  'Goodwin', 'Haynes', 'Ibrahim', 'Jordan', 'Kemp', 'Lowry', 'Maguire', 'Naylor',
  'Oldfield', 'Patel', 'Rahman', 'Slater', 'Todd', 'Ward', 'Wilkes', 'Zaman',
];

/** Country mix from the extract, weighted by customer count. UK dominates at ~91%. */
export const COUNTRIES: { value: string; weight: number }[] = [
  { value: 'United Kingdom', weight: 9100 },
  { value: 'Germany', weight: 152 },
  { value: 'France', weight: 143 },
  { value: 'EIRE', weight: 128 },
  { value: 'Spain', weight: 61 },
  { value: 'Netherlands', weight: 41 },
  { value: 'Belgium', weight: 35 },
  { value: 'Switzerland', weight: 31 },
  { value: 'Portugal', weight: 29 },
  { value: 'Australia', weight: 21 },
  { value: 'Norway', weight: 19 },
  { value: 'Italy', weight: 16 },
  { value: 'Channel Islands', weight: 15 },
  { value: 'Finland', weight: 14 },
  { value: 'Cyprus', weight: 14 },
  { value: 'Sweden', weight: 13 },
  { value: 'Austria', weight: 12 },
  { value: 'Denmark', weight: 12 },
  { value: 'Poland', weight: 11 },
  { value: 'Japan', weight: 11 },
  { value: 'Israel', weight: 9 },
  { value: 'USA', weight: 8 },
  { value: 'Hong Kong', weight: 7 },
  { value: 'Singapore', weight: 6 },
  { value: 'Iceland', weight: 5 },
  { value: 'Canada', weight: 4 },
  { value: 'Greece', weight: 4 },
  { value: 'Malta', weight: 3 },
  { value: 'RSA', weight: 3 },
  { value: 'Lebanon', weight: 2 },
  { value: 'Lithuania', weight: 2 },
  { value: 'European Community', weight: 2 },
  { value: 'Brazil', weight: 2 },
  { value: 'Czech Republic', weight: 2 },
  { value: 'Bahrain', weight: 1 },
  { value: 'Saudi Arabia', weight: 1 },
  { value: 'Unspecified', weight: 1 },
];

/** Stock codes and descriptions from the extract. Descriptions drift under a stable code. */
export const STOCK = [
  ['85123A', 'WHITE HANGING HEART T-LIGHT HOLDER', 2.55],
  ['71053', 'WHITE METAL LANTERN', 3.39],
  ['84406B', 'CREAM CUPID HEARTS COAT HANGER', 2.75],
  ['84029G', 'KNITTED UNION FLAG HOT WATER BOTTLE', 3.39],
  ['84029E', 'RED WOOLLY HOTTIE WHITE HEART', 3.39],
  ['22752', 'SET 7 BABUSHKA NESTING BOXES', 7.65],
  ['21730', 'GLASS STAR FROSTED T-LIGHT HOLDER', 4.25],
  ['22633', 'HAND WARMER UNION JACK', 1.85],
  ['22632', 'HAND WARMER RED POLKA DOT', 1.85],
  ['84879', 'ASSORTED COLOUR BIRD ORNAMENT', 1.69],
  ['21232', 'STRAWBERRY CERAMIC TRINKET BOX', 1.25],
  ['83026', 'BLUE POLKADOT WATERING CAN', 2.95],
  ['22960', 'JAM MAKING SET WITH JARS', 4.25],
  ['85099B', 'JUMBO BAG RED RETROSPOT', 1.95],
  ['21976', 'ASSORTED COLOURS SILK FAN', 0.85],
  ['23256', 'CHILDRENS CUTLERY SPACEBOY', 4.25],
  ['22086', 'PAPER CHAIN KIT 50S CHRISTMAS', 2.95],
  ['22114', 'MINI LOAF BAKING CASE', 1.25],
  ['22803', 'IVORY JUMBO BAG', 2.08],
  ['22961', 'JAM MAKING SET PRINTED', 1.45],
  ['20725', 'LUNCH BAG RED RETROSPOT', 1.65],
  ['20727', 'LUNCH BAG BLACK SKULL', 1.65],
  ['22383', 'LUNCH BAG SUKI DESIGN', 1.65],
  ['21034', 'RATHBONE RED DINNER PLATE', 2.95],
  ['21035', 'SET/2 RED RETROSPOT TEA TOWELS', 2.95],
  ['84997B', 'RED 3 PIECE RETROSPOT CUTLERY SET', 3.75],
  ['84997A', 'BLUE 3 PIECE POLKADOT CUTLERY SET', 3.75],
  ['84991', '60 TEATIME FAIRY CAKE CASES', 0.55],
  ['84519A', 'TOMATO PAINTED PLATE', 2.95],
  ['84519B', 'CARROT PAINTED PLATE', 2.95],
  ['21108', 'FAIRY CAKE FLANNEL ASSORTED COLOUR', 2.55],
  ['47566', 'TEXTURED GLASS JAR WITH LID', 1.25],
  ['23343', 'JUMBO BAG VINTAGE PAISLEY', 2.08],
  ['23344', 'JUMBO BAG VINTAGE DOILY', 2.08],
  ['23345', 'JUMBO BAG VINTAGE ROSE', 2.08],
  ['22469', 'HANGING HEART JAR T-LIGHT HOLDER', 1.25],
  ['22470', 'PACK OF 6 T-LIGHT HOLDERS', 2.95],
  ['23200', 'SET OF 3 CAKE TINS PANTRY DESIGN', 4.95],
  ['23201', 'SET OF 3 REGENCY CAKESTAND TIER', 9.95],
  ['22423', 'REGENCY CAKESTAND 3 TIER', 12.75],
  ['85099C', 'JUMBO BAG BAROQUE BLACK', 1.95],
  ['85099D', 'JUMBO BAG PINK POLKADOT', 1.95],
  ['21755', 'LOVE BUILDING BLOCK WORD', 5.95],
  ['21756', 'HOME BUILDING BLOCK WORD', 5.95],
  ['22629', 'SPACEBOY LUNCH BOX', 1.95],
  ['22630', 'DOLLY GIRL LUNCH BOX', 1.95],
  ['22326', 'ROUND SNACK BOXES SET OF 4', 2.95],
  ['20750', 'RED RETROSPOT MINI CASES', 1.25],
  ['84978', 'HANGING HEART T-LIGHT HOLDER', 0.85],
  ['84971', 'MEDINA LARGE T-LIGHT HOLDER', 1.45],
] as const;

/** Non-product lines the loader let through. They are 1.76% of revenue and must be visible. */
export const NON_PRODUCT = [
  ['POST', 'POSTAGE'],
  ['DOT', 'DOTCOM POSTAGE'],
  ['C2', 'CARRIAGE'],
  ['M', 'Manual'],
  ['BANK CHARGES', 'Bank Charges'],
  ['AMAZONFEE', 'AMAZON FEE'],
] as const;

export const CHANNELS = ['email', 'paid-social', 'direct-mail'] as const;

export const CUSTOMER_NAMES_NOTE =
  'Names are synthesised from a fixed pool; keys, countries and magnitudes come from the extract.';
