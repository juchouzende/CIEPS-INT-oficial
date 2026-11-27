
function mostrarArea(areaId) {
    const conteudo = document.querySelector(".conteudo");

    if (!conteudo) {
        return;
    }

    const areas = conteudo.querySelectorAll(
        ":scope > .area, :scope > .boas-vindas"
    );

    let areaEncontrada = false;

    areas.forEach(function (area) {
        const selecionada = area.id === areaId;

        if (selecionada) {
            areaEncontrada = true;
        }

        // Esconde todas as áreas que não foram selecionadas.
        area.hidden = !selecionada;

        if (selecionada) {
            area.style.setProperty("display", "block", "important");
        } else {
            area.style.setProperty("display", "none", "important");
        }
    });

    // Se a área não existir, volta para o início.
    if (!areaEncontrada) {
        areaId = "inicio";

        areas.forEach(function (area) {
            const selecionada = area.id === "inicio";

            area.hidden = !selecionada;

            if (selecionada) {
                area.style.setProperty("display", "block", "important");
            } else {
                area.style.setProperty("display", "none", "important");
            }
        });
    }

    // Atualiza o destaque do menu lateral e superior.
    document.querySelectorAll("a[data-area]").forEach(function (link) {
        link.classList.toggle(
            "ativo",
            link.dataset.area === areaId
        );
    });

    // Retorna ao topo ao trocar de seção.
    window.scrollTo({
        top: 0,
        left: 0,
        behavior: "auto"
    });

    conteudo.scrollTop = 0;
}

document.addEventListener("DOMContentLoaded", function () {

    // Move a mensagem do Flask para a área de destino.
    const mensagensGlobais = document.getElementById(
        "mensagens-globais"
    );

    const areaInicial =
        window.location.hash.replace("#", "") || "inicio";

    const destinoMensagem =
        document.getElementById(areaInicial) ||
        document.getElementById("inicio");

    if (mensagensGlobais && destinoMensagem) {
        destinoMensagem.insertBefore(
            mensagensGlobais,
            destinoMensagem.firstChild
        );
    }

    // Navegação pelos menus e cards.
    document.addEventListener("click", function (evento) {
        const link = evento.target.closest("a[data-area]");

        if (!link) {
            return;
        }

        const areaId = link.dataset.area;

        if (!areaId || !document.getElementById(areaId)) {
            return;
        }

        evento.preventDefault();

        mostrarArea(areaId);

        history.replaceState(
            null,
            "",
            "#" + areaId
        );
    });

    // Abre a área indicada no endereço.
    function carregarAreaPeloEndereco() {
        const areaId = window.location.hash.replace("#", "");

        if (areaId && document.getElementById(areaId)) {
            mostrarArea(areaId);
        } else {
            mostrarArea("inicio");
        }
    }

    carregarAreaPeloEndereco();

    window.addEventListener(
        "hashchange",
        carregarAreaPeloEndereco
    );
});
