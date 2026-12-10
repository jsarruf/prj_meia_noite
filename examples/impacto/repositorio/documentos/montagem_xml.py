from xml.etree.ElementTree import SubElement


def montar_xml_nfce(inf_nfe, modelo, ambiente, taxa_demo):
    if modelo == 65 and ambiente == "homologação":
        if taxa_demo is None:
            raise ValueError("vTaxaDemo obrigatório")
        SubElement(inf_nfe, "vTaxaDemo").text = f"{taxa_demo:.2f}"
