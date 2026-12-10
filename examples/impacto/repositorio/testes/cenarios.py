def teste_xml_nfce_homologacao(montar_xml, inf_nfe):
    montar_xml(inf_nfe, 65, "homologação", 1.25)
    assert inf_nfe.findtext("vTaxaDemo") == "1.25"
