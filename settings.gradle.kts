rootProject.name = "kmp-wizard"
enableFeaturePreview("TYPESAFE_PROJECT_ACCESSORS")

pluginManagement {
    listOf(repositories, dependencyResolutionManagement.repositories).forEach {
        it.apply {
            val kotlin_repo_url: String? by settings
            kotlin_repo_url?.let { maven(it) }
            google {
                mavenContent {
                    includeGroupAndSubgroups("androidx")
                    includeGroupAndSubgroups("com.android")
                    includeGroupAndSubgroups("com.google")
                }
            }
            mavenCentral()
            gradlePluginPortal()
        }
    }
}

dependencyResolutionManagement {
    versionCatalogs {
        create("libs") {
            val kotlin_version: String? = settings.providers.gradleProperty("kotlin_version").orNull
            if (kotlin_version != null) {
                version("kotlin", kotlin_version)
            }
        }
    }
}

include(":composeApp")
include(":server")
include(":shared")
