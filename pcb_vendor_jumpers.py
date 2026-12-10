"""Manually checked vendor defaults, bound to original board bytes."""
DIGIPOT_SHA='9e467fdf0751ce114af4daef47a0c0b7e0a6398a6fd7313bc461fce7499d41b1'
SOURCE='https://docs.soldered.com/digipot/hardware/#jumper-details'
CATALOG={DIGIPOT_SHA:{
    'JP1':{'layer':'F.Cu','bridges':[[['1','VCC'],['2','Net-(JP1-Pad2)']]],'source':SOURCE},
    'JP2':{'layer':'F.Cu','bridges':[[['1','Net-(JP2-Pad1)'],['2','VCC']],[['2','VCC'],['3','Net-(JP2-Pad3)']]],'source':SOURCE},
}}

